"""Strict query plan summaries: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_digest.adaptive_dimension_window import (
    classify_adaptive_dimension_window,
)
from acme_data.domains.semantic.dimension.dimension_digest.regional_dimension_audit import RegionalDimensionAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictQueryPlanSummaryStatus(StrEnum):
    """Where a strict query plan summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictQueryPlanSummary:
    """A strict query plan summary as the query plan team keeps it."""

    code: str
    title: str
    timezone: str
    created_at: int
    score: float
    version: int
    notes: str
    amount: float
    status: StrictQueryPlanSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryPlanSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictQueryPlanSummaryStatus) -> bool:
        match self.status:
            case StrictQueryPlanSummaryStatus.OPEN:
                return next_ == StrictQueryPlanSummaryStatus.ARCHIVED
            case StrictQueryPlanSummaryStatus.IN_REVIEW:
                match next_:
                    case StrictQueryPlanSummaryStatus.REOPENED:
                        return True
                return False
            case StrictQueryPlanSummaryStatus.RESOLVED:
                match next_:
                    case StrictQueryPlanSummaryStatus.REOPENED | StrictQueryPlanSummaryStatus.ARCHIVED:
                        return True
                return False
            case StrictQueryPlanSummaryStatus.REOPENED:
                return next_ == StrictQueryPlanSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictQueryPlanSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query plan summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(float(self.created_at) + self.amount, 2)

    def copy(self) -> StrictQueryPlanSummary:
        return StrictQueryPlanSummary(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            created_at=self.created_at,
            score=self.score,
            version=self.version,
            notes=self.notes,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_query_plan_summary(code: str, title: str) -> StrictQueryPlanSummary:
    """Starts a strict query plan summary in status open."""
    return StrictQueryPlanSummary(
        code=code,
        title=title,
        timezone="",
        created_at=0,
        score=0.0,
        version=0,
        notes="",
        amount=0.0,
        status=StrictQueryPlanSummaryStatus.OPEN,
    )


class StrictQueryPlanSummaryStep(Protocol):
    """One step of the strict query plan summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictQueryPlanSummary, value: float) -> float: ...


@dataclass
class MinimumStrictQueryPlanSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictQueryPlanSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStrictQueryPlanSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictQueryPlanSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictQueryPlanSummaryAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: StrictQueryPlanSummary, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapStrictQueryPlanSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictQueryPlanSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictQueryPlanSummaryEngine:
    """Runs the strict query plan summary steps in order and keeps a trace of each."""

    steps: list[StrictQueryPlanSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictQueryPlanSummary) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[StrictQueryPlanSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_query_plan_summary_engine(flags: Registry) -> StrictQueryPlanSummaryEngine:
    return StrictQueryPlanSummaryEngine(
        steps=[MinimumStrictQueryPlanSummaryAdjuster(minimum=49.3), FlaggedStrictQueryPlanSummaryAdjuster(flags=flags, flag="strict-query-plan-summary-lenient", percent=-6.8), StrictQueryPlanSummaryAmountOffsetAdjuster(weight=1.95), CapStrictQueryPlanSummaryAdjuster(cap=16812.0)],
        trace=[],
        floor=4.7,
        ceiling=89970.2,
    )


@dataclass
class StrictQueryPlanSummaryView:
    """How screens and exports show a strict query plan summary."""

    code: str
    title_text: str
    timezone: str
    created_at: str
    score: str
    version: str
    notes: str
    amount: str
    status_label: str


def to_strict_query_plan_summary_view(item: StrictQueryPlanSummary) -> StrictQueryPlanSummaryView:
    return StrictQueryPlanSummaryView(
        code=item.code,
        title_text=truncate(item.title, 64),
        timezone=item.timezone,
        created_at=str(item.created_at),
        score=format(item.score, ".2f"),
        version=str(item.version),
        notes=item.notes,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_query_plan_summary_views(items: list[StrictQueryPlanSummary]) -> list[StrictQueryPlanSummaryView]:
    views: list[StrictQueryPlanSummaryView] = []
    for item in items:
        views.append(to_strict_query_plan_summary_view(item))
    return views


def sum_strict_query_plan_summary_view(view: StrictQueryPlanSummaryView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_score = float(view.score)
    parsed_version = int(view.version)
    return float(parsed_created_at) + parsed_score + float(parsed_version)


@dataclass
class StrictQueryPlanSummaryReport:
    """Totals of strict query plan summaries by title."""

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


def build_strict_query_plan_summary_report(
    title: str,
    items: list[StrictQueryPlanSummary],
    clock: Clock,
) -> StrictQueryPlanSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictQueryPlanSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_strict_query_plan_summary(score: float) -> str:
    """Names the band a strict query plan summary score falls in."""
    if score < 27.8:
        return "ok"
    if score < 84.6:
        return "low"
    return "watch"


def strict_query_plan_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_regional_dimension_audits_for_summary(items: list[RegionalDimensionAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_query_plan_summaries_from_audit(
    items: list[RegionalDimensionAudit],
) -> list[StrictQueryPlanSummary]:
    out: list[StrictQueryPlanSummary] = []
    for item in items:
        derived = new_strict_query_plan_summary(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def project_strict_query_plan_summary(item: StrictQueryPlanSummary) -> str:
    return classify_adaptive_dimension_window(item.adjusted_exposure())
