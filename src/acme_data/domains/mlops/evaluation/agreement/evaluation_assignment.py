"""Evaluation assignments: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationAssignmentStatus(StrEnum):
    """Where a evaluation assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class EvaluationAssignment:
    """A evaluation assignment. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    segment: str
    region: str
    retries: int
    row_count: int
    duration_minutes: int
    locale: str
    owner_team: str
    status: EvaluationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: EvaluationAssignmentStatus) -> bool:
        match self.status:
            case EvaluationAssignmentStatus.PLANNED:
                return next_ == EvaluationAssignmentStatus.IN_PROGRESS or next_ == EvaluationAssignmentStatus.COMPLETED
            case EvaluationAssignmentStatus.SCHEDULED:
                match next_:
                    case EvaluationAssignmentStatus.COMPLETED | EvaluationAssignmentStatus.CANCELLED:
                        return True
                return False
            case EvaluationAssignmentStatus.IN_PROGRESS:
                return next_ == EvaluationAssignmentStatus.CANCELLED
            case EvaluationAssignmentStatus.COMPLETED:
                match next_:
                    case EvaluationAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'evaluation assignment'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.duration_minutes) - self.budget, 2)

    def copy(self) -> EvaluationAssignment:
        return EvaluationAssignment(
            code=self.code,
            label=self.label,
            budget=self.budget,
            segment=self.segment,
            region=self.region,
            retries=self.retries,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            locale=self.locale,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_evaluation_assignment(code: str, label: str) -> EvaluationAssignment:
    """Starts a evaluation assignment in status planned."""
    return EvaluationAssignment(
        code=code,
        label=label,
        budget=0.0,
        segment="",
        region="",
        retries=0,
        row_count=0,
        duration_minutes=0,
        locale="",
        owner_team="",
        status=EvaluationAssignmentStatus.PLANNED,
    )


class EvaluationAssignmentFactor(Protocol):
    """One step of the evaluation assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationAssignment, value: float) -> float: ...


@dataclass
class FlaggedEvaluationAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationAssignmentRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: EvaluationAssignment, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredEvaluationAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class EvaluationAssignmentEngine:
    """Runs the evaluation assignment steps in order and keeps a trace of each."""

    steps: list[EvaluationAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationAssignment) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[EvaluationAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_assignment_engine(flags: Registry) -> EvaluationAssignmentEngine:
    return EvaluationAssignmentEngine(
        steps=[FlaggedEvaluationAssignmentAdjuster(flags=flags, flag="evaluation-assignment-seasonal", percent=-7.1), EvaluationAssignmentRetriesOffsetAdjuster(weight=0.54), TieredEvaluationAssignmentAdjuster(bounds=[431.0, 1042.0, 6748.0], rates=[1.17, 1.16, 1.01])],
        trace=[],
        floor=4.7,
        ceiling=13663.6,
    )


@dataclass
class EvaluationAssignmentView:
    """How screens and exports show a evaluation assignment."""

    code: str
    label: str
    budget: str
    segment: str
    region_text: str
    retries_text: str
    row_count: str
    duration_minutes: str
    locale: str
    owner_team_text: str
    status_label: str


def to_evaluation_assignment_view(item: EvaluationAssignment) -> EvaluationAssignmentView:
    return EvaluationAssignmentView(
        code=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        segment=item.segment,
        region_text=item.region,
        retries_text=str(item.retries),
        row_count=str(item.row_count),
        duration_minutes=str(item.duration_minutes),
        locale=item.locale,
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_assignment_views(items: list[EvaluationAssignment]) -> list[EvaluationAssignmentView]:
    views: list[EvaluationAssignmentView] = []
    for item in items:
        views.append(to_evaluation_assignment_view(item))
    return views


def sum_evaluation_assignment_view(view: EvaluationAssignmentView) -> float:
    parsed_budget = float(view.budget)
    parsed_retries = int(view.retries_text)
    parsed_row_count = int(view.row_count)
    return parsed_budget + float(parsed_retries) + float(parsed_row_count)


@dataclass
class EvaluationAssignmentReport:
    """Totals of evaluation assignments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_evaluation_assignment_report(
    title: str,
    items: list[EvaluationAssignment],
    clock: Clock,
) -> EvaluationAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def evaluation_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_evaluation_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
