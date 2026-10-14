"""Quarantine policies: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QuarantinePolicyStatus(StrEnum):
    """Where a quarantine policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QuarantinePolicy:
    """One quarantine policy, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    grace_days: int
    version: int
    retries: int
    bytes_scanned: int
    priority: int
    dataset_id: str
    ends_at: int
    status: QuarantinePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantinePolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QuarantinePolicyStatus) -> bool:
        match self.status:
            case QuarantinePolicyStatus.PROPOSED:
                return next_ == QuarantinePolicyStatus.APPROVED or next_ == QuarantinePolicyStatus.REJECTED
            case QuarantinePolicyStatus.APPROVED:
                return next_ == QuarantinePolicyStatus.REJECTED or next_ == QuarantinePolicyStatus.WITHDRAWN
            case QuarantinePolicyStatus.REJECTED:
                match next_:
                    case QuarantinePolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantinePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.ends_at) + float(self.priority), 2)

    def copy(self) -> QuarantinePolicy:
        return QuarantinePolicy(
            code=self.code,
            title=self.title,
            notes=self.notes,
            grace_days=self.grace_days,
            version=self.version,
            retries=self.retries,
            bytes_scanned=self.bytes_scanned,
            priority=self.priority,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_policy(code: str, title: str) -> QuarantinePolicy:
    """Starts a quarantine policy in status proposed."""
    return QuarantinePolicy(
        code=code,
        title=title,
        notes="",
        grace_days=0,
        version=0,
        retries=0,
        bytes_scanned=0,
        priority=0,
        dataset_id="",
        ends_at=0,
        status=QuarantinePolicyStatus.PROPOSED,
    )


class QuarantinePolicyRule(Protocol):
    """A rule a quarantine policy must pass. Check returns its problems, or none."""

    def check(self, item: QuarantinePolicy) -> list[str]: ...


@dataclass
class QuarantinePolicyRequiredNotesRule:
    message: str

    def check(self, item: QuarantinePolicy) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantinePolicyCodePrefixRule:
    prefix: str

    def check(self, item: QuarantinePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantinePolicyTitleLengthRule:
    max_length: int

    def check(self, item: QuarantinePolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantinePolicyRetriesRangeRule:
    min: int
    max: int

    def check(self, item: QuarantinePolicy) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class QuarantinePolicyRequiredTitleRule:
    message: str

    def check(self, item: QuarantinePolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantinePolicyRequiredCodeRule:
    message: str

    def check(self, item: QuarantinePolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantinePolicyValidator:
    """Runs every rule of a quarantine policy."""

    rules: list[QuarantinePolicyRule]

    def validate(self, item: QuarantinePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantinePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantinePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_policy_validator() -> QuarantinePolicyValidator:
    return QuarantinePolicyValidator(
        rules=[QuarantinePolicyRequiredNotesRule(message="quarantine policy needs a value"), QuarantinePolicyCodePrefixRule(prefix="REF"), QuarantinePolicyTitleLengthRule(max_length=1000), QuarantinePolicyRetriesRangeRule(min=64, max=86400), QuarantinePolicyRequiredTitleRule(message="quarantine policy needs an entry"), QuarantinePolicyRequiredCodeRule(message="quarantine policy needs an entry")],
    )


class QuarantinePolicyAdjuster(Protocol):
    """One step of the quarantine policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantinePolicy, value: float) -> float: ...


@dataclass
class QuarantinePolicyGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: QuarantinePolicy, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class RoundingQuarantinePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QuarantinePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedQuarantinePolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QuarantinePolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantinePolicyEngine:
    """Runs the quarantine policy steps in order and keeps a trace of each."""

    steps: list[QuarantinePolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QuarantinePolicy) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[QuarantinePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_quarantine_policy_engine(flags: Registry) -> QuarantinePolicyEngine:
    return QuarantinePolicyEngine(
        steps=[QuarantinePolicyGraceDaysOffsetAdjuster(weight=0.81), RoundingQuarantinePolicyAdjuster(step=0.25), FlaggedQuarantinePolicyAdjuster(flags=flags, flag="quarantine-policy-seasonal", percent=-8.6)],
        trace=[],
        floor=2.7,
        ceiling=97232.3,
    )


@dataclass
class QuarantinePolicyReport:
    """Totals of quarantine policies by title."""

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


def build_quarantine_policy_report(
    title: str,
    items: list[QuarantinePolicy],
    clock: Clock,
) -> QuarantinePolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return QuarantinePolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_quarantine_policy_code(code: str) -> str:
    """Puts a quarantine policy code in its canonical QP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QP-"):
        return clean
    return f"QP-{clean.replace(' ', '-')}"


def quarantine_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
