"""Lenient experiment summaries: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientExperimentSummaryStatus(StrEnum):
    """Where a lenient experiment summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientExperimentSummary:
    """One lenient experiment summary, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    currency: str
    notes: str
    segment: str
    window_days: int
    phone: str
    category: str
    unit: str
    maximum: float
    status: LenientExperimentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExperimentSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientExperimentSummaryStatus) -> bool:
        match self.status:
            case LenientExperimentSummaryStatus.OPEN:
                return next_ == LenientExperimentSummaryStatus.IN_REVIEW
            case LenientExperimentSummaryStatus.IN_REVIEW:
                match next_:
                    case LenientExperimentSummaryStatus.RESOLVED | LenientExperimentSummaryStatus.REOPENED:
                        return True
                return False
            case LenientExperimentSummaryStatus.RESOLVED:
                return next_ == LenientExperimentSummaryStatus.REOPENED
            case LenientExperimentSummaryStatus.REOPENED:
                return next_ == LenientExperimentSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientExperimentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient experiment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(self.maximum * float(self.window_days), 2)

    def copy(self) -> LenientExperimentSummary:
        return LenientExperimentSummary(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            currency=self.currency,
            notes=self.notes,
            segment=self.segment,
            window_days=self.window_days,
            phone=self.phone,
            category=self.category,
            unit=self.unit,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_experiment_summary(code: str, label: str) -> LenientExperimentSummary:
    """Starts a lenient experiment summary in status open."""
    return LenientExperimentSummary(
        code=code,
        label=label,
        owner_id="",
        currency="",
        notes="",
        segment="",
        window_days=0,
        phone="",
        category="",
        unit="",
        maximum=0.0,
        status=LenientExperimentSummaryStatus.OPEN,
    )


class LenientExperimentSummaryModifier(Protocol):
    """One step of the lenient experiment summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientExperimentSummary, value: float) -> float: ...


@dataclass
class PercentLenientExperimentSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientExperimentSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientExperimentSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientExperimentSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentLenientExperimentSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LenientExperimentSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientExperimentSummaryEngine:
    """Runs the lenient experiment summary steps in order and keeps a trace of each."""

    steps: list[LenientExperimentSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientExperimentSummary) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientExperimentSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_experiment_summary_engine() -> LenientExperimentSummaryEngine:
    return LenientExperimentSummaryEngine(
        steps=[PercentLenientExperimentSummaryAdjuster(percent=-21.3), TieredLenientExperimentSummaryAdjuster(bounds=[4843.0, 6047.0, 7019.0], rates=[0.88, 0.97, 1.0]), SegmentLenientExperimentSummaryAdjuster(factors={"retail": 0.9, "north": 0.9, "south": 0.81})],
        trace=[],
        floor=0.6,
        ceiling=90913.6,
    )


@dataclass
class LenientExperimentSummaryView:
    """How screens and exports show a lenient experiment summary."""

    code: str
    label: str
    owner_id: str
    currency: str
    notes_text: str
    segment: str
    window_days_text: str
    phone: str
    category: str
    unit_text: str
    maximum: str
    status_label: str


def to_lenient_experiment_summary_view(item: LenientExperimentSummary) -> LenientExperimentSummaryView:
    return LenientExperimentSummaryView(
        code=item.code,
        label=item.label,
        owner_id=truncate(item.owner_id, 64),
        currency=item.currency,
        notes_text=truncate(item.notes, 40),
        segment=item.segment,
        window_days_text=str(item.window_days),
        phone=truncate(item.phone, 64),
        category=item.category,
        unit_text=truncate(item.unit, 64),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_experiment_summary_views(
    items: list[LenientExperimentSummary],
) -> list[LenientExperimentSummaryView]:
    views: list[LenientExperimentSummaryView] = []
    for item in items:
        views.append(to_lenient_experiment_summary_view(item))
    return views


def sum_lenient_experiment_summary_view(view: LenientExperimentSummaryView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_maximum = float(view.maximum)
    return float(parsed_window_days) + parsed_maximum


@dataclass
class LenientExperimentSummaryReport:
    """Totals of lenient experiment summaries by segment."""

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


def build_lenient_experiment_summary_report(
    title: str,
    items: list[LenientExperimentSummary],
    clock: Clock,
) -> LenientExperimentSummaryReport:
    groups: dict[str, list[LenientExperimentSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientExperimentSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return LenientExperimentSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_lenient_experiment_summary_code(code: str) -> str:
    """Puts a lenient experiment summary code in its canonical LES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LES-"):
        return clean
    return f"LES-{clean.replace(' ', '-')}"


def lenient_experiment_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_lenient_experiment_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-experiment-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_experiment_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
