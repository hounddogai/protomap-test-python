"""Primary chargeback baselines: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryChargebackBaselineStatus(StrEnum):
    """Where a primary chargeback baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryChargebackBaseline:
    """A primary chargeback baseline as the chargeback team keeps it."""

    code: str
    title: str
    tags: list[str]
    approved: bool
    ceiling: float
    status: PrimaryChargebackBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryChargebackBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryChargebackBaselineStatus) -> bool:
        match self.status:
            case PrimaryChargebackBaselineStatus.PLANNED:
                return next_ == PrimaryChargebackBaselineStatus.IN_PROGRESS
            case PrimaryChargebackBaselineStatus.SCHEDULED:
                return next_ == PrimaryChargebackBaselineStatus.COMPLETED
            case PrimaryChargebackBaselineStatus.IN_PROGRESS:
                match next_:
                    case PrimaryChargebackBaselineStatus.COMPLETED | PrimaryChargebackBaselineStatus.CANCELLED:
                        return True
                return False
            case PrimaryChargebackBaselineStatus.COMPLETED:
                return next_ == PrimaryChargebackBaselineStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryChargebackBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary chargeback baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary chargeback baseline'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> PrimaryChargebackBaseline:
        return PrimaryChargebackBaseline(
            code=self.code,
            title=self.title,
            tags=self.tags,
            approved=self.approved,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_chargeback_baseline(code: str, title: str) -> PrimaryChargebackBaseline:
    """Starts a primary chargeback baseline in status planned."""
    return PrimaryChargebackBaseline(
        code=code,
        title=title,
        tags=[],
        approved=False,
        ceiling=0.0,
        status=PrimaryChargebackBaselineStatus.PLANNED,
    )


class PrimaryChargebackBaselineStep(Protocol):
    """One step of the primary chargeback baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryChargebackBaseline, value: float) -> float: ...


@dataclass
class MinimumPrimaryChargebackBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryChargebackBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryChargebackBaselineCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: PrimaryChargebackBaseline, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TitlePrimaryChargebackBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryChargebackBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryChargebackBaselineEngine:
    """Runs the primary chargeback baseline steps in order and keeps a trace of each."""

    steps: list[PrimaryChargebackBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryChargebackBaseline) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryChargebackBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_chargeback_baseline_engine() -> PrimaryChargebackBaselineEngine:
    return PrimaryChargebackBaselineEngine(
        steps=[MinimumPrimaryChargebackBaselineAdjuster(minimum=43.2), PrimaryChargebackBaselineCeilingOffsetAdjuster(weight=1.29), TitlePrimaryChargebackBaselineAdjuster(factors={"north": 1.21, "south": 1.01, "central": 1.23})],
        trace=[],
        floor=0.0,
        ceiling=11331.0,
    )


@dataclass
class PrimaryChargebackBaselineView:
    """How screens and exports show a primary chargeback baseline."""

    code: str
    title_text: str
    approved: str
    ceiling: str
    status_label: str


def to_primary_chargeback_baseline_view(item: PrimaryChargebackBaseline) -> PrimaryChargebackBaselineView:
    return PrimaryChargebackBaselineView(
        code=item.code,
        title_text=item.title,
        approved=f"{item.approved}",
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_chargeback_baseline_views(
    items: list[PrimaryChargebackBaseline],
) -> list[PrimaryChargebackBaselineView]:
    views: list[PrimaryChargebackBaselineView] = []
    for item in items:
        views.append(to_primary_chargeback_baseline_view(item))
    return views


def sum_primary_chargeback_baseline_view(view: PrimaryChargebackBaselineView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class PrimaryChargebackBaselineReport:
    """Totals of primary chargeback baselines by title."""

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


def build_primary_chargeback_baseline_report(
    title: str,
    items: list[PrimaryChargebackBaseline],
    clock: Clock,
) -> PrimaryChargebackBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryChargebackBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_chargeback_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_chargeback_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_primary_chargeback_baseline_code(code: str) -> str:
    """Puts a primary chargeback baseline code in its canonical PCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCB-"):
        return clean
    return f"PCB-{clean.replace(' ', '-')}"


def classify_primary_chargeback_baseline(score: float) -> str:
    """Names the band a primary chargeback baseline score falls in."""
    if score < 17.5:
        return "medium"
    if score < 66.3:
        return "low"
    if score < 92.8:
        return "critical"
    return "ok"
