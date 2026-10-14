"""Scheduled dimension thresholds: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledDimensionThresholdStatus(StrEnum):
    """Where a scheduled dimension threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledDimensionThreshold:
    """A scheduled dimension threshold as the dimension team keeps it."""

    code: str
    label: str
    version: int
    quantity: int
    rate: float
    budget: float
    drift: float
    row_count: int
    status: ScheduledDimensionThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDimensionThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDimensionThresholdStatus) -> bool:
        match self.status:
            case ScheduledDimensionThresholdStatus.PLANNED:
                return next_ == ScheduledDimensionThresholdStatus.SCHEDULED or next_ == ScheduledDimensionThresholdStatus.IN_PROGRESS
            case ScheduledDimensionThresholdStatus.SCHEDULED:
                return next_ == ScheduledDimensionThresholdStatus.IN_PROGRESS
            case ScheduledDimensionThresholdStatus.IN_PROGRESS:
                match next_:
                    case ScheduledDimensionThresholdStatus.COMPLETED:
                        return True
                return False
            case ScheduledDimensionThresholdStatus.COMPLETED:
                return next_ == ScheduledDimensionThresholdStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledDimensionThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled dimension threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(self.rate - float(self.row_count), 2)

    def copy(self) -> ScheduledDimensionThreshold:
        return ScheduledDimensionThreshold(
            code=self.code,
            label=self.label,
            version=self.version,
            quantity=self.quantity,
            rate=self.rate,
            budget=self.budget,
            drift=self.drift,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_dimension_threshold(code: str, label: str) -> ScheduledDimensionThreshold:
    """Starts a scheduled dimension threshold in status planned."""
    return ScheduledDimensionThreshold(
        code=code,
        label=label,
        version=0,
        quantity=0,
        rate=0.0,
        budget=0.0,
        drift=0.0,
        row_count=0,
        status=ScheduledDimensionThresholdStatus.PLANNED,
    )


class ScheduledDimensionThresholdRule(Protocol):
    """A rule a scheduled dimension threshold must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDimensionThreshold) -> list[str]: ...


@dataclass
class ScheduledDimensionThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledDimensionThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDimensionThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledDimensionThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledDimensionThresholdRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledDimensionThreshold) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ScheduledDimensionThresholdQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDimensionThreshold) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledDimensionThresholdVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDimensionThreshold) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ScheduledDimensionThresholdValidator:
    """Runs every rule of a scheduled dimension threshold."""

    rules: list[ScheduledDimensionThresholdRule]

    def validate(self, item: ScheduledDimensionThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledDimensionThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDimensionThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_dimension_threshold_validator() -> ScheduledDimensionThresholdValidator:
    return ScheduledDimensionThresholdValidator(
        rules=[ScheduledDimensionThresholdCodeLengthRule(max_length=16), ScheduledDimensionThresholdCodePrefixRule(prefix="Q"), ScheduledDimensionThresholdRateRangeRule(min=1.1, max=715.3), ScheduledDimensionThresholdQuantityRangeRule(min=16, max=64), ScheduledDimensionThresholdVersionRangeRule(min=64, max=1000)],
    )


@dataclass
class ScheduledDimensionThresholdReport:
    """Totals of scheduled dimension thresholds by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_dimension_threshold_report(
    title: str,
    items: list[ScheduledDimensionThreshold],
    clock: Clock,
) -> ScheduledDimensionThresholdReport:
    groups: dict[str, list[ScheduledDimensionThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledDimensionThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return ScheduledDimensionThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_dimension_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-dimension-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_dimension_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
