"""Rolling cursor audits: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_request.batched_throttle_milestone import (
    BatchedThrottleMilestone,
)
from acme_data.domains.ingestion.throttle.throttle_request.rolling_throttle_request import (
    classify_rolling_throttle_request,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingCursorAuditStatus(StrEnum):
    """Where a rolling cursor audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingCursorAudit:
    """One rolling cursor audit, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    capacity: int
    attempts: int
    status: RollingCursorAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCursorAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingCursorAuditStatus) -> bool:
        match self.status:
            case RollingCursorAuditStatus.PROPOSED:
                match next_:
                    case RollingCursorAuditStatus.REJECTED | RollingCursorAuditStatus.WITHDRAWN:
                        return True
                return False
            case RollingCursorAuditStatus.APPROVED:
                match next_:
                    case RollingCursorAuditStatus.WITHDRAWN:
                        return True
                return False
            case RollingCursorAuditStatus.REJECTED:
                return next_ == RollingCursorAuditStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingCursorAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling cursor audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.capacity) + float(self.attempts), 2)

    def copy(self) -> RollingCursorAudit:
        return RollingCursorAudit(
            code=self.code,
            title=self.title,
            retries=self.retries,
            capacity=self.capacity,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_cursor_audit(code: str, title: str) -> RollingCursorAudit:
    """Starts a rolling cursor audit in status proposed."""
    return RollingCursorAudit(
        code=code,
        title=title,
        retries=0,
        capacity=0,
        attempts=0,
        status=RollingCursorAuditStatus.PROPOSED,
    )


class RollingCursorAuditRule(Protocol):
    """A rule a rolling cursor audit must pass. Check returns its problems, or none."""

    def check(self, item: RollingCursorAudit) -> list[str]: ...


@dataclass
class RollingCursorAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: RollingCursorAudit) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class RollingCursorAuditCodePrefixRule:
    prefix: str

    def check(self, item: RollingCursorAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingCursorAuditRequiredTitleRule:
    message: str

    def check(self, item: RollingCursorAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingCursorAuditCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollingCursorAudit) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingCursorAuditTitleLengthRule:
    max_length: int

    def check(self, item: RollingCursorAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCursorAuditValidator:
    """Runs every rule of a rolling cursor audit."""

    rules: list[RollingCursorAuditRule]

    def validate(self, item: RollingCursorAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCursorAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCursorAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_cursor_audit_validator() -> RollingCursorAuditValidator:
    return RollingCursorAuditValidator(
        rules=[RollingCursorAuditRetriesRangeRule(min=16, max=1000), RollingCursorAuditCodePrefixRule(prefix="OPS"), RollingCursorAuditRequiredTitleRule(message="rolling cursor audit needs an entry"), RollingCursorAuditCapacityRangeRule(min=64, max=1000), RollingCursorAuditTitleLengthRule(max_length=16)],
    )


class RollingCursorAuditFactor(Protocol):
    """One step of the rolling cursor audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingCursorAudit, value: float) -> float: ...


@dataclass
class FlaggedRollingCursorAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingCursorAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingCursorAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingCursorAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingCursorAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingCursorAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollingCursorAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingCursorAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingCursorAuditEngine:
    """Runs the rolling cursor audit steps in order and keeps a trace of each."""

    steps: list[RollingCursorAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingCursorAudit) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingCursorAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_cursor_audit_engine(flags: Registry) -> RollingCursorAuditEngine:
    return RollingCursorAuditEngine(
        steps=[FlaggedRollingCursorAuditAdjuster(flags=flags, flag="rolling-cursor-audit-pending", percent=6.0), PercentRollingCursorAuditAdjuster(percent=24.0), CapRollingCursorAuditAdjuster(cap=27514.0), TieredRollingCursorAuditAdjuster(bounds=[8639.0, 9380.0], rates=[1.15, 1.15])],
        trace=[],
        floor=2.0,
        ceiling=47603.8,
    )


@dataclass
class RollingCursorAuditReport:
    """Totals of rolling cursor audits by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rolling_cursor_audit_report(
    title: str,
    items: list[RollingCursorAudit],
    clock: Clock,
) -> RollingCursorAuditReport:
    groups: dict[str, list[RollingCursorAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingCursorAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return RollingCursorAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_cursor_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_rolling_cursor_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-cursor-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_cursor_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_batched_throttle_milestones_for_audit(items: list[BatchedThrottleMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_rolling_cursor_audits_from_milestone(items: list[BatchedThrottleMilestone]) -> list[RollingCursorAudit]:
    out: list[RollingCursorAudit] = []
    for item in items:
        derived = new_rolling_cursor_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_rolling_cursor_audit(item: RollingCursorAudit) -> str:
    return classify_rolling_throttle_request(item.adjusted_load())
