"""Regional metric summaries: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_entry.manual_experiment_summary import (
    manual_experiment_summary_weight,
)
from acme_data.domains.experimentation.experiment.experiment_entry.regional_experiment_draft import (
    RegionalExperimentDraft,
)
from acme_data.domains.experimentation.metric.exception.metric_assignment import MetricAssignment
from acme_data.domains.experimentation.metric.exception.primary_metric_exception import (
    primary_metric_exception_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalMetricSummaryStatus(StrEnum):
    """Where a regional metric summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalMetricSummary:
    """A regional metric summary as the metric team keeps it."""

    code: str
    title: str
    cost: float
    segment: str
    visible: bool
    label: str
    ends_at: int
    phone: str
    updated_at: int
    margin: float
    status: RegionalMetricSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricSummaryStatus) -> bool:
        match self.status:
            case RegionalMetricSummaryStatus.NEW:
                match next_:
                    case RegionalMetricSummaryStatus.QUEUED | RegionalMetricSummaryStatus.DONE:
                        return True
                return False
            case RegionalMetricSummaryStatus.QUEUED:
                match next_:
                    case RegionalMetricSummaryStatus.FAILED:
                        return True
                return False
            case RegionalMetricSummaryStatus.RUNNING:
                return next_ == RegionalMetricSummaryStatus.DONE or next_ == RegionalMetricSummaryStatus.FAILED
            case RegionalMetricSummaryStatus.DONE:
                return next_ == RegionalMetricSummaryStatus.FAILED
        return False

    def move_to(self, next_: RegionalMetricSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional metric summary'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.ends_at) - self.margin, 2)

    def copy(self) -> RegionalMetricSummary:
        return RegionalMetricSummary(
            code=self.code,
            title=self.title,
            cost=self.cost,
            segment=self.segment,
            visible=self.visible,
            label=self.label,
            ends_at=self.ends_at,
            phone=self.phone,
            updated_at=self.updated_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_metric_summary(code: str, title: str) -> RegionalMetricSummary:
    """Starts a regional metric summary in status new."""
    return RegionalMetricSummary(
        code=code,
        title=title,
        cost=0.0,
        segment="",
        visible=False,
        label="",
        ends_at=0,
        phone="",
        updated_at=0,
        margin=0.0,
        status=RegionalMetricSummaryStatus.NEW,
    )


class RegionalMetricSummaryRule(Protocol):
    """A rule a regional metric summary must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricSummary) -> list[str]: ...


@dataclass
class RegionalMetricSummaryMarginRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMetricSummary) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMetricSummaryVisibleGuardRule:
    limit: float

    def check(self, item: RegionalMetricSummary) -> list[str]:
        if item.visible and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while visible"]
        return []


@dataclass
class RegionalMetricSummaryRequiredLabelRule:
    message: str

    def check(self, item: RegionalMetricSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricSummaryEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalMetricSummary) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMetricSummaryRequiredTitleRule:
    message: str

    def check(self, item: RegionalMetricSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricSummaryValidator:
    """Runs every rule of a regional metric summary."""

    rules: list[RegionalMetricSummaryRule]

    def validate(self, item: RegionalMetricSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMetricSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_summary_validator() -> RegionalMetricSummaryValidator:
    return RegionalMetricSummaryValidator(
        rules=[RegionalMetricSummaryMarginRangeRule(min=6.7, max=3582.9), RegionalMetricSummaryVisibleGuardRule(limit=3.2), RegionalMetricSummaryRequiredLabelRule(message="regional metric summary needs this field"), RegionalMetricSummaryEndsAtRangeRule(min=16, max=86400), RegionalMetricSummaryRequiredTitleRule(message="regional metric summary needs an entry")],
    )


class RegionalMetricSummaryAdjuster(Protocol):
    """One step of the regional metric summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMetricSummary, value: float) -> float: ...


@dataclass
class TieredRegionalMetricSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalMetricSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRegionalMetricSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalMetricSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalMetricSummaryUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: RegionalMetricSummary, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class SegmentRegionalMetricSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RegionalMetricSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalMetricSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMetricSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalMetricSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalMetricSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalMetricSummaryEngine:
    """Runs the regional metric summary steps in order and keeps a trace of each."""

    steps: list[RegionalMetricSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalMetricSummary) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalMetricSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_metric_summary_engine() -> RegionalMetricSummaryEngine:
    return RegionalMetricSummaryEngine(
        steps=[TieredRegionalMetricSummaryAdjuster(bounds=[6036.0, 8406.0], rates=[1.2, 1.17]), PercentRegionalMetricSummaryAdjuster(percent=17.3), RegionalMetricSummaryUpdatedAtOffsetAdjuster(weight=0.93), SegmentRegionalMetricSummaryAdjuster(factors={"east": 0.92, "north": 1.19, "online": 0.87}), RoundingRegionalMetricSummaryAdjuster(step=5.0), CapRegionalMetricSummaryAdjuster(cap=27394.0)],
        trace=[],
        floor=0.4,
        ceiling=5179.8,
    )


@dataclass
class RegionalMetricSummaryView:
    """How screens and exports show a regional metric summary."""

    code_text: str
    title: str
    cost: str
    segment: str
    visible_text: str
    label: str
    ends_at: str
    phone: str
    updated_at: str
    margin_text: str
    status_label: str


def to_regional_metric_summary_view(item: RegionalMetricSummary) -> RegionalMetricSummaryView:
    return RegionalMetricSummaryView(
        code_text=item.code,
        title=item.title,
        cost=format(item.cost, ".2f"),
        segment=truncate(item.segment, 64),
        visible_text=f"{item.visible}",
        label=truncate(item.label, 64),
        ends_at=str(item.ends_at),
        phone=item.phone,
        updated_at=str(item.updated_at),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_metric_summary_views(items: list[RegionalMetricSummary]) -> list[RegionalMetricSummaryView]:
    views: list[RegionalMetricSummaryView] = []
    for item in items:
        views.append(to_regional_metric_summary_view(item))
    return views


def sum_regional_metric_summary_view(view: RegionalMetricSummaryView) -> float:
    parsed_cost = float(view.cost)
    parsed_ends_at = int(view.ends_at)
    parsed_updated_at = int(view.updated_at)
    return parsed_cost + float(parsed_ends_at) + float(parsed_updated_at)


@dataclass
class RegionalMetricSummaryReport:
    """Totals of regional metric summaries by segment."""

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


def build_regional_metric_summary_report(
    title: str,
    items: list[RegionalMetricSummary],
    clock: Clock,
) -> RegionalMetricSummaryReport:
    groups: dict[str, list[RegionalMetricSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalMetricSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return RegionalMetricSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_regional_metric_summary(score: float) -> str:
    """Names the band a regional metric summary score falls in."""
    if score < 39.7:
        return "critical"
    if score < 58.6:
        return "ok"
    return "watch"


def normalize_regional_metric_summary_code(code: str) -> str:
    """Puts a regional metric summary code in its canonical RMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RMS-"):
        return clean
    return f"RMS-{clean.replace(' ', '-')}"


def regional_metric_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_experiment_drafts_for_summary(items: list[RegionalExperimentDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_regional_metric_summaries_from_draft(
    items: list[RegionalExperimentDraft],
) -> list[RegionalMetricSummary]:
    out: list[RegionalMetricSummary] = []
    for item in items:
        derived = new_regional_metric_summary(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_regional_metric_summary(item: RegionalMetricSummary) -> float:
    return manual_experiment_summary_weight(2, True)


def summarize_metric_assignments_for_summary(items: list[MetricAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_regional_metric_summaries_from_assignment(items: list[MetricAssignment]) -> list[RegionalMetricSummary]:
    out: list[RegionalMetricSummary] = []
    for item in items:
        derived = new_regional_metric_summary(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_regional_metric_summary(item: RegionalMetricSummary) -> str:
    return primary_metric_exception_bucket(item.weighted_volume())
