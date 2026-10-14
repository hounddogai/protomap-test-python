"""Feature view reviews: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_adjustment.legacy_rollback_adjustment import (
    LegacyRollbackAdjustment,
    legacy_rollback_adjustment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewReviewStatus(StrEnum):
    """Where a feature view review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewReview:
    """A feature view review. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    expires_at: int
    window_days: int
    segment: str
    timezone: str
    ceiling: float
    channel: str
    floor_value: float
    rate: float
    status: FeatureViewReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewReviewStatus) -> bool:
        match self.status:
            case FeatureViewReviewStatus.PLANNED:
                return next_ == FeatureViewReviewStatus.COMPLETED or next_ == FeatureViewReviewStatus.CANCELLED
            case FeatureViewReviewStatus.SCHEDULED:
                return next_ == FeatureViewReviewStatus.IN_PROGRESS
            case FeatureViewReviewStatus.IN_PROGRESS:
                return next_ == FeatureViewReviewStatus.COMPLETED or next_ == FeatureViewReviewStatus.CANCELLED
            case FeatureViewReviewStatus.COMPLETED:
                return next_ == FeatureViewReviewStatus.CANCELLED
        return False

    def move_to(self, next_: FeatureViewReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'feature view review'} {self.code}"

    def net_load(self) -> float:
        return round(self.rate - self.ceiling, 2)

    def copy(self) -> FeatureViewReview:
        return FeatureViewReview(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            expires_at=self.expires_at,
            window_days=self.window_days,
            segment=self.segment,
            timezone=self.timezone,
            ceiling=self.ceiling,
            channel=self.channel,
            floor_value=self.floor_value,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_feature_view_review(code: str, label: str) -> FeatureViewReview:
    """Starts a feature view review in status planned."""
    return FeatureViewReview(
        code=code,
        label=label,
        ratio=0.0,
        expires_at=0,
        window_days=0,
        segment="",
        timezone="",
        ceiling=0.0,
        channel="",
        floor_value=0.0,
        rate=0.0,
        status=FeatureViewReviewStatus.PLANNED,
    )


class FeatureViewReviewRule(Protocol):
    """A rule a feature view review must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewReview) -> list[str]: ...


@dataclass
class FeatureViewReviewRequiredSegmentRule:
    message: str

    def check(self, item: FeatureViewReview) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewReviewRequiredTimezoneRule:
    message: str

    def check(self, item: FeatureViewReview) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewReviewCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewReview) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewReviewWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewReview) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewReviewLabelLengthRule:
    max_length: int

    def check(self, item: FeatureViewReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewReviewRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewReviewValidator:
    """Runs every rule of a feature view review."""

    rules: list[FeatureViewReviewRule]

    def validate(self, item: FeatureViewReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_review_validator() -> FeatureViewReviewValidator:
    return FeatureViewReviewValidator(
        rules=[FeatureViewReviewRequiredSegmentRule(message="feature view review needs a value"), FeatureViewReviewRequiredTimezoneRule(message="feature view review needs an entry"), FeatureViewReviewCeilingRangeRule(min=8.9, max=2110.2), FeatureViewReviewWindowDaysRangeRule(min=120, max=3600), FeatureViewReviewLabelLengthRule(max_length=3600), FeatureViewReviewRequiredCodeRule(message="feature view review needs a value")],
    )


class FeatureViewReviewStep(Protocol):
    """One step of the feature view review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewReview, value: float) -> float: ...


@dataclass
class PercentFeatureViewReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FeatureViewReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFeatureViewReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFeatureViewReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentFeatureViewReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: FeatureViewReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFeatureViewReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFeatureViewReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FeatureViewReviewEngine:
    """Runs the feature view review steps in order and keeps a trace of each."""

    steps: list[FeatureViewReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FeatureViewReview) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_feature_view_review_engine(flags: Registry) -> FeatureViewReviewEngine:
    return FeatureViewReviewEngine(
        steps=[PercentFeatureViewReviewAdjuster(percent=-3.9), TieredFeatureViewReviewAdjuster(bounds=[1800.0, 3402.0], rates=[1.07, 0.89]), RoundingFeatureViewReviewAdjuster(step=0.25), SegmentFeatureViewReviewAdjuster(factors={"south": 1.29, "central": 1.37, "west": 1.16}), MinimumFeatureViewReviewAdjuster(minimum=45.6), FlaggedFeatureViewReviewAdjuster(flags=flags, flag="feature-view-review-fallback", percent=-0.7)],
        trace=[],
        floor=1.0,
        ceiling=71927.1,
    )


@dataclass
class FeatureViewReviewView:
    """How screens and exports show a feature view review."""

    code_text: str
    label: str
    ratio_text: str
    expires_at: str
    window_days: str
    segment: str
    timezone_text: str
    ceiling_text: str
    channel: str
    floor_value: str
    rate: str
    status_label: str


def to_feature_view_review_view(item: FeatureViewReview) -> FeatureViewReviewView:
    return FeatureViewReviewView(
        code_text=item.code,
        label=item.label,
        ratio_text=format(item.ratio, ".2f"),
        expires_at=str(item.expires_at),
        window_days=str(item.window_days),
        segment=item.segment,
        timezone_text=item.timezone,
        ceiling_text=format(item.ceiling, ".2f"),
        channel=truncate(item.channel, 40),
        floor_value=format(item.floor_value, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_review_views(items: list[FeatureViewReview]) -> list[FeatureViewReviewView]:
    views: list[FeatureViewReviewView] = []
    for item in items:
        views.append(to_feature_view_review_view(item))
    return views


def sum_feature_view_review_view(view: FeatureViewReviewView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_expires_at = int(view.expires_at)
    parsed_window_days = int(view.window_days)
    return parsed_ratio + float(parsed_expires_at) + float(parsed_window_days)


@dataclass
class FeatureViewReviewReport:
    """Totals of feature view reviews by segment."""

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


def build_feature_view_review_report(
    title: str,
    items: list[FeatureViewReview],
    clock: Clock,
) -> FeatureViewReviewReport:
    groups: dict[str, list[FeatureViewReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return FeatureViewReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_feature_view_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_feature_view_review_code(code: str) -> str:
    """Puts a feature view review code in its canonical FVR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVR-"):
        return clean
    return f"FVR-{clean.replace(' ', '-')}"


def summarize_legacy_rollback_adjustments_for_review(items: list[LegacyRollbackAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_feature_view_reviews_from_adjustment(items: list[LegacyRollbackAdjustment]) -> list[FeatureViewReview]:
    out: list[FeatureViewReview] = []
    for item in items:
        derived = new_feature_view_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_feature_view_review(item: FeatureViewReview) -> str:
    return legacy_rollback_adjustment_bucket(item.net_load())
