"""Capped retention allocations: the record, its validation rules, reports, and policies."""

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


class CappedRetentionAllocationStatus(StrEnum):
    """Where a capped retention allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedRetentionAllocation:
    """The record of a capped retention allocation and its current status."""

    code: str
    label: str
    minimum: float
    budget: float
    row_count: int
    name: str
    status: CappedRetentionAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRetentionAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedRetentionAllocationStatus) -> bool:
        match self.status:
            case CappedRetentionAllocationStatus.PLANNED:
                return next_ == CappedRetentionAllocationStatus.IN_PROGRESS or next_ == CappedRetentionAllocationStatus.CANCELLED
            case CappedRetentionAllocationStatus.SCHEDULED:
                return next_ == CappedRetentionAllocationStatus.COMPLETED
            case CappedRetentionAllocationStatus.IN_PROGRESS:
                return next_ == CappedRetentionAllocationStatus.CANCELLED
            case CappedRetentionAllocationStatus.COMPLETED:
                match next_:
                    case CappedRetentionAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRetentionAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped retention allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(self.budget + float(self.row_count), 2)

    def copy(self) -> CappedRetentionAllocation:
        return CappedRetentionAllocation(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            budget=self.budget,
            row_count=self.row_count,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_retention_allocation(code: str, label: str) -> CappedRetentionAllocation:
    """Starts a capped retention allocation in status planned."""
    return CappedRetentionAllocation(
        code=code,
        label=label,
        minimum=0.0,
        budget=0.0,
        row_count=0,
        name="",
        status=CappedRetentionAllocationStatus.PLANNED,
    )


class CappedRetentionAllocationRule(Protocol):
    """A rule a capped retention allocation must pass. Check returns its problems, or none."""

    def check(self, item: CappedRetentionAllocation) -> list[str]: ...


@dataclass
class CappedRetentionAllocationRequiredCodeRule:
    message: str

    def check(self, item: CappedRetentionAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRetentionAllocationCodePrefixRule:
    prefix: str

    def check(self, item: CappedRetentionAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedRetentionAllocationMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CappedRetentionAllocation) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedRetentionAllocationCodeLengthRule:
    max_length: int

    def check(self, item: CappedRetentionAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRetentionAllocationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CappedRetentionAllocation) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedRetentionAllocationValidator:
    """Runs every rule of a capped retention allocation."""

    rules: list[CappedRetentionAllocationRule]

    def validate(self, item: CappedRetentionAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRetentionAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRetentionAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_retention_allocation_validator() -> CappedRetentionAllocationValidator:
    return CappedRetentionAllocationValidator(
        rules=[CappedRetentionAllocationRequiredCodeRule(message="capped retention allocation needs an entry"), CappedRetentionAllocationCodePrefixRule(prefix="Q"), CappedRetentionAllocationMinimumRangeRule(min=9.0, max=1121.4), CappedRetentionAllocationCodeLengthRule(max_length=64), CappedRetentionAllocationRowCountRangeRule(min=120, max=255)],
    )


@dataclass
class CappedRetentionAllocationReport:
    """Totals of capped retention allocations by label."""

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


def build_capped_retention_allocation_report(
    title: str,
    items: list[CappedRetentionAllocation],
    clock: Clock,
) -> CappedRetentionAllocationReport:
    groups: dict[str, list[CappedRetentionAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedRetentionAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return CappedRetentionAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_retention_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_capped_retention_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-retention-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_retention_allocation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def capped_retention_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7814.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7814.0:
            break
        spent += amount
        accepted += 1
    return accepted
