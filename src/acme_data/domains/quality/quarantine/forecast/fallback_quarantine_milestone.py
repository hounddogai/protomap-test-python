"""Fallback quarantine milestones: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackQuarantineMilestoneStatus(StrEnum):
    """Where a fallback quarantine milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackQuarantineMilestone:
    """A fallback quarantine milestone as the quarantine team keeps it."""

    code: str
    label: str
    description: str
    category: str
    unit: str
    capacity: int
    status: FallbackQuarantineMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQuarantineMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackQuarantineMilestoneStatus) -> bool:
        match self.status:
            case FallbackQuarantineMilestoneStatus.PLANNED:
                return next_ == FallbackQuarantineMilestoneStatus.CANCELLED
            case FallbackQuarantineMilestoneStatus.SCHEDULED:
                return next_ == FallbackQuarantineMilestoneStatus.IN_PROGRESS or next_ == FallbackQuarantineMilestoneStatus.CANCELLED
            case FallbackQuarantineMilestoneStatus.IN_PROGRESS:
                return next_ == FallbackQuarantineMilestoneStatus.COMPLETED or next_ == FallbackQuarantineMilestoneStatus.CANCELLED
            case FallbackQuarantineMilestoneStatus.COMPLETED:
                match next_:
                    case FallbackQuarantineMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQuarantineMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback quarantine milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback quarantine milestone'} {self.code}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> FallbackQuarantineMilestone:
        return FallbackQuarantineMilestone(
            code=self.code,
            label=self.label,
            description=self.description,
            category=self.category,
            unit=self.unit,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_quarantine_milestone(code: str, label: str) -> FallbackQuarantineMilestone:
    """Starts a fallback quarantine milestone in status planned."""
    return FallbackQuarantineMilestone(
        code=code,
        label=label,
        description="",
        category="",
        unit="",
        capacity=0,
        status=FallbackQuarantineMilestoneStatus.PLANNED,
    )


class FallbackQuarantineMilestoneRule(Protocol):
    """A rule a fallback quarantine milestone must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQuarantineMilestone) -> list[str]: ...


@dataclass
class FallbackQuarantineMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: FallbackQuarantineMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQuarantineMilestoneCapacityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackQuarantineMilestone) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackQuarantineMilestoneRequiredCategoryRule:
    message: str

    def check(self, item: FallbackQuarantineMilestone) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackQuarantineMilestoneValidator:
    """Runs every rule of a fallback quarantine milestone."""

    rules: list[FallbackQuarantineMilestoneRule]

    def validate(self, item: FallbackQuarantineMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackQuarantineMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQuarantineMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_quarantine_milestone_validator() -> FallbackQuarantineMilestoneValidator:
    return FallbackQuarantineMilestoneValidator(
        rules=[FallbackQuarantineMilestoneCodeLengthRule(max_length=86400), FallbackQuarantineMilestoneCapacityRangeRule(min=32, max=64), FallbackQuarantineMilestoneRequiredCategoryRule(message="fallback quarantine milestone needs this field")],
    )


@dataclass
class FallbackQuarantineMilestoneReport:
    """Totals of fallback quarantine milestones by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_fallback_quarantine_milestone_report(
    title: str,
    items: list[FallbackQuarantineMilestone],
    clock: Clock,
) -> FallbackQuarantineMilestoneReport:
    groups: dict[str, list[FallbackQuarantineMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackQuarantineMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FallbackQuarantineMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_fallback_quarantine_milestone_code(code: str) -> str:
    """Puts a fallback quarantine milestone code in its canonical FQM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FQM-"):
        return clean
    return f"FQM-{clean.replace(' ', '-')}"


def fallback_quarantine_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
