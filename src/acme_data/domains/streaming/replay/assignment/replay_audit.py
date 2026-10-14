"""Replay audits: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayAuditStatus(StrEnum):
    """Where a replay audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ReplayAudit:
    """One replay audit, with what the planners need to act on it."""

    code: str
    label: str
    name: str
    unit: str
    expires_at: int
    visible: bool
    approved: bool
    channel: str
    threshold: float
    drift: float
    status: ReplayAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ReplayAuditStatus) -> bool:
        match self.status:
            case ReplayAuditStatus.DRAFT:
                match next_:
                    case ReplayAuditStatus.PENDING | ReplayAuditStatus.SUSPENDED:
                        return True
                return False
            case ReplayAuditStatus.PENDING:
                return next_ == ReplayAuditStatus.ACTIVE or next_ == ReplayAuditStatus.SUSPENDED
            case ReplayAuditStatus.ACTIVE:
                match next_:
                    case ReplayAuditStatus.SUSPENDED | ReplayAuditStatus.CLOSED:
                        return True
                return False
            case ReplayAuditStatus.SUSPENDED:
                match next_:
                    case ReplayAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(self.drift - float(self.expires_at), 2)

    def copy(self) -> ReplayAudit:
        return ReplayAudit(
            code=self.code,
            label=self.label,
            name=self.name,
            unit=self.unit,
            expires_at=self.expires_at,
            visible=self.visible,
            approved=self.approved,
            channel=self.channel,
            threshold=self.threshold,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_replay_audit(code: str, label: str) -> ReplayAudit:
    """Starts a replay audit in status draft."""
    return ReplayAudit(
        code=code,
        label=label,
        name="",
        unit="",
        expires_at=0,
        visible=False,
        approved=False,
        channel="",
        threshold=0.0,
        drift=0.0,
        status=ReplayAuditStatus.DRAFT,
    )


class ReplayAuditRule(Protocol):
    """A rule a replay audit must pass. Check returns its problems, or none."""

    def check(self, item: ReplayAudit) -> list[str]: ...


@dataclass
class ReplayAuditRequiredNameRule:
    message: str

    def check(self, item: ReplayAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayAuditDriftRangeRule:
    min: float
    max: float

    def check(self, item: ReplayAudit) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ReplayAuditUnitLengthRule:
    max_length: int

    def check(self, item: ReplayAudit) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayAuditNameLengthRule:
    max_length: int

    def check(self, item: ReplayAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayAuditCodeLengthRule:
    max_length: int

    def check(self, item: ReplayAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayAuditValidator:
    """Runs every rule of a replay audit."""

    rules: list[ReplayAuditRule]

    def validate(self, item: ReplayAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_audit_validator() -> ReplayAuditValidator:
    return ReplayAuditValidator(
        rules=[ReplayAuditRequiredNameRule(message="replay audit needs an entry"), ReplayAuditDriftRangeRule(min=1.2, max=2571.9), ReplayAuditUnitLengthRule(max_length=86400), ReplayAuditNameLengthRule(max_length=80), ReplayAuditCodeLengthRule(max_length=120)],
    )


class ReplayAuditFactor(Protocol):
    """One step of the replay audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayAudit, value: float) -> float: ...


@dataclass
class RoundingReplayAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplayAuditThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ReplayAudit, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class TieredReplayAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ReplayAuditEngine:
    """Runs the replay audit steps in order and keeps a trace of each."""

    steps: list[ReplayAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayAudit) -> float:
        current = item.projected_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_audit_engine() -> ReplayAuditEngine:
    return ReplayAuditEngine(
        steps=[RoundingReplayAuditAdjuster(step=0.05), ReplayAuditThresholdOffsetAdjuster(weight=0.38), TieredReplayAuditAdjuster(bounds=[4815.0, 8145.0, 9447.0], rates=[1.04, 1.03, 1.14])],
        trace=[],
        floor=4.7,
        ceiling=86712.5,
    )


@dataclass
class ReplayAuditReport:
    """Totals of replay audits by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_replay_audit_report(title: str, items: list[ReplayAudit], clock: Clock) -> ReplayAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ReplayAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def replay_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_replay_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
