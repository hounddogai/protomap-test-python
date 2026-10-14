"""Schedule assignments: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduleAssignmentStatus(StrEnum):
    """Where a schedule assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduleAssignment:
    """A schedule assignment as the schedule team keeps it."""

    code: str
    title: str
    partition: str
    discount: float
    category: str
    status: ScheduleAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduleAssignmentStatus) -> bool:
        match self.status:
            case ScheduleAssignmentStatus.OPEN:
                match next_:
                    case ScheduleAssignmentStatus.IN_REVIEW | ScheduleAssignmentStatus.RESOLVED:
                        return True
                return False
            case ScheduleAssignmentStatus.IN_REVIEW:
                match next_:
                    case ScheduleAssignmentStatus.RESOLVED:
                        return True
                return False
            case ScheduleAssignmentStatus.RESOLVED:
                return next_ == ScheduleAssignmentStatus.REOPENED or next_ == ScheduleAssignmentStatus.ARCHIVED
            case ScheduleAssignmentStatus.REOPENED:
                return next_ == ScheduleAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduleAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> ScheduleAssignment:
        return ScheduleAssignment(
            code=self.code,
            title=self.title,
            partition=self.partition,
            discount=self.discount,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_schedule_assignment(code: str, title: str) -> ScheduleAssignment:
    """Starts a schedule assignment in status open."""
    return ScheduleAssignment(
        code=code,
        title=title,
        partition="",
        discount=0.0,
        category="",
        status=ScheduleAssignmentStatus.OPEN,
    )


@dataclass
class ScheduleAssignmentView:
    """How screens and exports show a schedule assignment."""

    code_text: str
    title: str
    partition: str
    discount: str
    category_text: str
    status_label: str


def to_schedule_assignment_view(item: ScheduleAssignment) -> ScheduleAssignmentView:
    return ScheduleAssignmentView(
        code_text=item.code,
        title=truncate(item.title, 120),
        partition=truncate(item.partition, 120),
        discount=format(item.discount, ".2f"),
        category_text=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_schedule_assignment_views(items: list[ScheduleAssignment]) -> list[ScheduleAssignmentView]:
    views: list[ScheduleAssignmentView] = []
    for item in items:
        views.append(to_schedule_assignment_view(item))
    return views


def sum_schedule_assignment_view(view: ScheduleAssignmentView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


@dataclass
class ScheduleAssignmentReport:
    """Totals of schedule assignments by category."""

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


def build_schedule_assignment_report(
    title: str,
    items: list[ScheduleAssignment],
    clock: Clock,
) -> ScheduleAssignmentReport:
    groups: dict[str, list[ScheduleAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduleAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_schedule_assignment(score: float) -> str:
    """Names the band a schedule assignment score falls in."""
    if score < 23.7:
        return "high"
    if score < 40.2:
        return "ok"
    if score < 86.2:
        return "elevated"
    return "low"


def schedule_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24296.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24296.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schedule_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
