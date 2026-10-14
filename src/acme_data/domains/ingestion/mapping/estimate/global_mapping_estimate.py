"""Global mapping estimates: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.estimate.sync_run_estimate import (
    SyncRunEstimate,
    normalize_sync_run_estimate_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalMappingEstimateStatus(StrEnum):
    """Where a global mapping estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalMappingEstimate:
    """The record of a global mapping estimate and its current status."""

    code: str
    title: str
    maximum: float
    name: str
    priority: int
    margin: float
    status: GlobalMappingEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMappingEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalMappingEstimateStatus) -> bool:
        match self.status:
            case GlobalMappingEstimateStatus.OPEN:
                return next_ == GlobalMappingEstimateStatus.RESOLVED
            case GlobalMappingEstimateStatus.IN_REVIEW:
                return next_ == GlobalMappingEstimateStatus.ARCHIVED
            case GlobalMappingEstimateStatus.RESOLVED:
                match next_:
                    case GlobalMappingEstimateStatus.ARCHIVED:
                        return True
                return False
            case GlobalMappingEstimateStatus.REOPENED:
                match next_:
                    case GlobalMappingEstimateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMappingEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global mapping estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.priority) + self.margin, 2)

    def copy(self) -> GlobalMappingEstimate:
        return GlobalMappingEstimate(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            name=self.name,
            priority=self.priority,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_mapping_estimate(code: str, title: str) -> GlobalMappingEstimate:
    """Starts a global mapping estimate in status open."""
    return GlobalMappingEstimate(
        code=code,
        title=title,
        maximum=0.0,
        name="",
        priority=0,
        margin=0.0,
        status=GlobalMappingEstimateStatus.OPEN,
    )


class GlobalMappingEstimateRule(Protocol):
    """A rule a global mapping estimate must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMappingEstimate) -> list[str]: ...


@dataclass
class GlobalMappingEstimateMarginRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMappingEstimate) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class GlobalMappingEstimateRequiredNameRule:
    message: str

    def check(self, item: GlobalMappingEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMappingEstimateMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalMappingEstimate) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class GlobalMappingEstimateValidator:
    """Runs every rule of a global mapping estimate."""

    rules: list[GlobalMappingEstimateRule]

    def validate(self, item: GlobalMappingEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalMappingEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMappingEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_mapping_estimate_validator() -> GlobalMappingEstimateValidator:
    return GlobalMappingEstimateValidator(
        rules=[GlobalMappingEstimateMarginRangeRule(min=8.5, max=3814.2), GlobalMappingEstimateRequiredNameRule(message="global mapping estimate needs this field"), GlobalMappingEstimateMaximumRangeRule(min=7.3, max=4686.1)],
    )


class GlobalMappingEstimateFactor(Protocol):
    """One step of the global mapping estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMappingEstimate, value: float) -> float: ...


@dataclass
class TieredGlobalMappingEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalMappingEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlobalMappingEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalMappingEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalMappingEstimateMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: GlobalMappingEstimate, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TitleGlobalMappingEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalMappingEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalMappingEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalMappingEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalMappingEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalMappingEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalMappingEstimateEngine:
    """Runs the global mapping estimate steps in order and keeps a trace of each."""

    steps: list[GlobalMappingEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalMappingEstimate) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalMappingEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_mapping_estimate_engine(flags: Registry) -> GlobalMappingEstimateEngine:
    return GlobalMappingEstimateEngine(
        steps=[TieredGlobalMappingEstimateAdjuster(bounds=[331.0, 2459.0, 7348.0], rates=[0.9, 1.13, 1.14]), CapGlobalMappingEstimateAdjuster(cap=30383.0), GlobalMappingEstimateMaximumOffsetAdjuster(weight=1.03), TitleGlobalMappingEstimateAdjuster(factors={"north": 0.89, "east": 1.2}), FlaggedGlobalMappingEstimateAdjuster(flags=flags, flag="global-mapping-estimate-strict", percent=8.0), RoundingGlobalMappingEstimateAdjuster(step=0.25)],
        trace=[],
        floor=4.4,
        ceiling=7922.9,
    )


@dataclass
class GlobalMappingEstimateView:
    """How screens and exports show a global mapping estimate."""

    code: str
    title_text: str
    maximum: str
    name_text: str
    priority_text: str
    margin: str
    status_label: str


def to_global_mapping_estimate_view(item: GlobalMappingEstimate) -> GlobalMappingEstimateView:
    return GlobalMappingEstimateView(
        code=item.code,
        title_text=truncate(item.title, 64),
        maximum=format(item.maximum, ".2f"),
        name_text=item.name,
        priority_text=str(item.priority),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_mapping_estimate_views(items: list[GlobalMappingEstimate]) -> list[GlobalMappingEstimateView]:
    views: list[GlobalMappingEstimateView] = []
    for item in items:
        views.append(to_global_mapping_estimate_view(item))
    return views


def sum_global_mapping_estimate_view(view: GlobalMappingEstimateView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_priority = int(view.priority_text)
    parsed_margin = float(view.margin)
    return parsed_maximum + float(parsed_priority) + parsed_margin


@dataclass
class GlobalMappingEstimateReport:
    """Totals of global mapping estimates by title."""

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


def build_global_mapping_estimate_report(
    title: str,
    items: list[GlobalMappingEstimate],
    clock: Clock,
) -> GlobalMappingEstimateReport:
    groups: dict[str, list[GlobalMappingEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalMappingEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return GlobalMappingEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_mapping_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_global_mapping_estimate(score: float) -> str:
    """Names the band a global mapping estimate score falls in."""
    if score < 6.5:
        return "critical"
    if score < 86.8:
        return "minimal"
    if score < 99.6:
        return "high"
    return "elevated"


def summarize_sync_run_estimates_for_estimate(items: list[SyncRunEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_global_mapping_estimates_from_estimate(items: list[SyncRunEstimate]) -> list[GlobalMappingEstimate]:
    out: list[GlobalMappingEstimate] = []
    for item in items:
        derived = new_global_mapping_estimate(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_global_mapping_estimate(item: GlobalMappingEstimate) -> str:
    return normalize_sync_run_estimate_code(item.code)
