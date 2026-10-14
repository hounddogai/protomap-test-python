"""Strict notebook milestones: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictNotebookMilestoneStatus(StrEnum):
    """Where a strict notebook milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictNotebookMilestone:
    """The record of a strict notebook milestone and its current status."""

    code: str
    label: str
    budget: float
    maximum: float
    column: str
    checksum: str
    status: StrictNotebookMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictNotebookMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictNotebookMilestoneStatus) -> bool:
        match self.status:
            case StrictNotebookMilestoneStatus.CREATED:
                return next_ == StrictNotebookMilestoneStatus.VALIDATED
            case StrictNotebookMilestoneStatus.VALIDATED:
                return next_ == StrictNotebookMilestoneStatus.PUBLISHED or next_ == StrictNotebookMilestoneStatus.RETIRED
            case StrictNotebookMilestoneStatus.PUBLISHED:
                match next_:
                    case StrictNotebookMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictNotebookMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict notebook milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(self.budget + self.maximum, 2)

    def copy(self) -> StrictNotebookMilestone:
        return StrictNotebookMilestone(
            code=self.code,
            label=self.label,
            budget=self.budget,
            maximum=self.maximum,
            column=self.column,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_notebook_milestone(code: str, label: str) -> StrictNotebookMilestone:
    """Starts a strict notebook milestone in status created."""
    return StrictNotebookMilestone(
        code=code,
        label=label,
        budget=0.0,
        maximum=0.0,
        column="",
        checksum="",
        status=StrictNotebookMilestoneStatus.CREATED,
    )


class StrictNotebookMilestoneModifier(Protocol):
    """One step of the strict notebook milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictNotebookMilestone, value: float) -> float: ...


@dataclass
class CapStrictNotebookMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictNotebookMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStrictNotebookMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictNotebookMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictNotebookMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictNotebookMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictNotebookMilestoneBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: StrictNotebookMilestone, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumStrictNotebookMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictNotebookMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictNotebookMilestoneEngine:
    """Runs the strict notebook milestone steps in order and keeps a trace of each."""

    steps: list[StrictNotebookMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictNotebookMilestone) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictNotebookMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_notebook_milestone_engine() -> StrictNotebookMilestoneEngine:
    return StrictNotebookMilestoneEngine(
        steps=[CapStrictNotebookMilestoneAdjuster(cap=9265.0), PercentStrictNotebookMilestoneAdjuster(percent=13.0), TieredStrictNotebookMilestoneAdjuster(bounds=[2057.0, 6080.0], rates=[0.86, 0.98]), StrictNotebookMilestoneBudgetOffsetAdjuster(weight=0.11), MinimumStrictNotebookMilestoneAdjuster(minimum=42.7)],
        trace=[],
        floor=3.2,
        ceiling=34224.7,
    )


@dataclass
class StrictNotebookMilestoneView:
    """How screens and exports show a strict notebook milestone."""

    code: str
    label: str
    budget: str
    maximum: str
    column: str
    checksum: str
    status_label: str


def to_strict_notebook_milestone_view(item: StrictNotebookMilestone) -> StrictNotebookMilestoneView:
    return StrictNotebookMilestoneView(
        code=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        maximum=format(item.maximum, ".2f"),
        column=truncate(item.column, 120),
        checksum=truncate(item.checksum, 40),
        status_label=f"{item.status}".upper(),
    )


def to_strict_notebook_milestone_views(items: list[StrictNotebookMilestone]) -> list[StrictNotebookMilestoneView]:
    views: list[StrictNotebookMilestoneView] = []
    for item in items:
        views.append(to_strict_notebook_milestone_view(item))
    return views


def sum_strict_notebook_milestone_view(view: StrictNotebookMilestoneView) -> float:
    parsed_budget = float(view.budget)
    parsed_maximum = float(view.maximum)
    return parsed_budget + parsed_maximum


@dataclass
class StrictNotebookMilestoneReport:
    """Totals of strict notebook milestones by label."""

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


def build_strict_notebook_milestone_report(
    title: str,
    items: list[StrictNotebookMilestone],
    clock: Clock,
) -> StrictNotebookMilestoneReport:
    groups: dict[str, list[StrictNotebookMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictNotebookMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return StrictNotebookMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_notebook_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_strict_notebook_milestone(score: float) -> str:
    """Names the band a strict notebook milestone score falls in."""
    if score < 19.8:
        return "medium"
    if score < 55.9:
        return "elevated"
    if score < 68.7:
        return "low"
    if score < 78.7:
        return "minimal"
    return "high"


def strict_notebook_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
