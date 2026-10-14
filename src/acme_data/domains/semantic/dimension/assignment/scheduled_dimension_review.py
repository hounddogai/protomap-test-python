"""Scheduled dimension reviews: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rolling_path_rollup.global_join_path_rollup import GlobalJoinPathRollup
from acme_data.domains.semantic.join_path.rolling_path_rollup.primary_join_path_batch import (
    classify_primary_join_path_batch,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledDimensionReviewStatus(StrEnum):
    """Where a scheduled dimension review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledDimensionReview:
    """The record of a scheduled dimension review and its current status."""

    code: str
    title: str
    ceiling: float
    column: str
    visible: bool
    name: str
    region: str
    status: ScheduledDimensionReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDimensionReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDimensionReviewStatus) -> bool:
        match self.status:
            case ScheduledDimensionReviewStatus.IDLE:
                match next_:
                    case ScheduledDimensionReviewStatus.READY | ScheduledDimensionReviewStatus.DRAINING:
                        return True
                return False
            case ScheduledDimensionReviewStatus.WARMING:
                match next_:
                    case ScheduledDimensionReviewStatus.DRAINING:
                        return True
                return False
            case ScheduledDimensionReviewStatus.READY:
                match next_:
                    case ScheduledDimensionReviewStatus.STOPPED:
                        return True
                return False
            case ScheduledDimensionReviewStatus.DRAINING:
                return next_ == ScheduledDimensionReviewStatus.STOPPED
        return False

    def move_to(self, next_: ScheduledDimensionReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled dimension review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> ScheduledDimensionReview:
        return ScheduledDimensionReview(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            column=self.column,
            visible=self.visible,
            name=self.name,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_dimension_review(code: str, title: str) -> ScheduledDimensionReview:
    """Starts a scheduled dimension review in status idle."""
    return ScheduledDimensionReview(
        code=code,
        title=title,
        ceiling=0.0,
        column="",
        visible=False,
        name="",
        region="",
        status=ScheduledDimensionReviewStatus.IDLE,
    )


class ScheduledDimensionReviewRule(Protocol):
    """A rule a scheduled dimension review must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDimensionReview) -> list[str]: ...


@dataclass
class ScheduledDimensionReviewColumnLengthRule:
    max_length: int

    def check(self, item: ScheduledDimensionReview) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDimensionReviewCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledDimensionReview) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledDimensionReviewVisibleGuardRule:
    limit: float

    def check(self, item: ScheduledDimensionReview) -> list[str]:
        if item.visible and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while visible"]
        return []


@dataclass
class ScheduledDimensionReviewValidator:
    """Runs every rule of a scheduled dimension review."""

    rules: list[ScheduledDimensionReviewRule]

    def validate(self, item: ScheduledDimensionReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDimensionReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDimensionReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_dimension_review_validator() -> ScheduledDimensionReviewValidator:
    return ScheduledDimensionReviewValidator(
        rules=[ScheduledDimensionReviewColumnLengthRule(max_length=86400), ScheduledDimensionReviewCeilingRangeRule(min=9.9, max=688.6), ScheduledDimensionReviewVisibleGuardRule(limit=4.7)],
    )


class ScheduledDimensionReviewModifier(Protocol):
    """One step of the scheduled dimension review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDimensionReview, value: float) -> float: ...


@dataclass
class RegionScheduledDimensionReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ScheduledDimensionReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledDimensionReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDimensionReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledDimensionReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDimensionReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledDimensionReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledDimensionReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledDimensionReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledDimensionReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledDimensionReviewEngine:
    """Runs the scheduled dimension review steps in order and keeps a trace of each."""

    steps: list[ScheduledDimensionReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledDimensionReview) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ScheduledDimensionReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_dimension_review_engine() -> ScheduledDimensionReviewEngine:
    return ScheduledDimensionReviewEngine(
        steps=[RegionScheduledDimensionReviewAdjuster(factors={"east": 0.8, "central": 0.91, "north": 1.31}), CapScheduledDimensionReviewAdjuster(cap=28732.0), RoundingScheduledDimensionReviewAdjuster(step=0.25), TieredScheduledDimensionReviewAdjuster(bounds=[1260.0, 2366.0, 5047.0], rates=[1.09, 0.85, 1.07]), MinimumScheduledDimensionReviewAdjuster(minimum=48.3)],
        trace=[],
        floor=2.2,
        ceiling=16820.9,
    )


@dataclass
class ScheduledDimensionReviewView:
    """How screens and exports show a scheduled dimension review."""

    code: str
    title: str
    ceiling: str
    column: str
    visible: str
    name: str
    region: str
    status_label: str


def to_scheduled_dimension_review_view(item: ScheduledDimensionReview) -> ScheduledDimensionReviewView:
    return ScheduledDimensionReviewView(
        code=item.code,
        title=truncate(item.title, 80),
        ceiling=format(item.ceiling, ".2f"),
        column=item.column,
        visible=f"{item.visible}",
        name=item.name,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_dimension_review_views(
    items: list[ScheduledDimensionReview],
) -> list[ScheduledDimensionReviewView]:
    views: list[ScheduledDimensionReviewView] = []
    for item in items:
        views.append(to_scheduled_dimension_review_view(item))
    return views


def sum_scheduled_dimension_review_view(view: ScheduledDimensionReviewView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class ScheduledDimensionReviewReport:
    """Totals of scheduled dimension reviews by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_scheduled_dimension_review_report(
    title: str,
    items: list[ScheduledDimensionReview],
    clock: Clock,
) -> ScheduledDimensionReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledDimensionReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_dimension_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_dimension_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_dimension_review_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_scheduled_dimension_review(score: float) -> str:
    """Names the band a scheduled dimension review score falls in."""
    if score < 7.8:
        return "critical"
    if score < 45.6:
        return "high"
    if score < 77.1:
        return "elevated"
    if score < 77.2:
        return "watch"
    return "low"


def summarize_global_join_path_rollups_for_review(items: list[GlobalJoinPathRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_dimension_reviews_from_rollup(
    items: list[GlobalJoinPathRollup],
) -> list[ScheduledDimensionReview]:
    out: list[ScheduledDimensionReview] = []
    for item in items:
        derived = new_scheduled_dimension_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_scheduled_dimension_review(item: ScheduledDimensionReview) -> str:
    return classify_primary_join_path_batch(item.measured_value())
