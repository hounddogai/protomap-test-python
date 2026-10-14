"""Seasonal schema metrics: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_claim.default_consumer_lag_claim import (
    DefaultConsumerLagClaim,
    default_consumer_lag_claim_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class SeasonalSchemaMetricStatus(StrEnum):
    """Where a seasonal schema metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalSchemaMetric:
    """The record of a seasonal schema metric and its current status."""

    code: str
    title: str
    job_id: str
    duration_minutes: int
    segment: str
    ceiling: float
    checksum: str
    sample_rate: float
    status: SeasonalSchemaMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSchemaMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSchemaMetricStatus) -> bool:
        match self.status:
            case SeasonalSchemaMetricStatus.PLANNED:
                return next_ == SeasonalSchemaMetricStatus.SCHEDULED or next_ == SeasonalSchemaMetricStatus.COMPLETED
            case SeasonalSchemaMetricStatus.SCHEDULED:
                return next_ == SeasonalSchemaMetricStatus.IN_PROGRESS or next_ == SeasonalSchemaMetricStatus.COMPLETED
            case SeasonalSchemaMetricStatus.IN_PROGRESS:
                match next_:
                    case SeasonalSchemaMetricStatus.CANCELLED:
                        return True
                return False
            case SeasonalSchemaMetricStatus.COMPLETED:
                return next_ == SeasonalSchemaMetricStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalSchemaMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal schema metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal schema metric'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) + self.sample_rate, 2)

    def copy(self) -> SeasonalSchemaMetric:
        return SeasonalSchemaMetric(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            duration_minutes=self.duration_minutes,
            segment=self.segment,
            ceiling=self.ceiling,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_schema_metric(code: str, title: str) -> SeasonalSchemaMetric:
    """Starts a seasonal schema metric in status planned."""
    return SeasonalSchemaMetric(
        code=code,
        title=title,
        job_id="",
        duration_minutes=0,
        segment="",
        ceiling=0.0,
        checksum="",
        sample_rate=0.0,
        status=SeasonalSchemaMetricStatus.PLANNED,
    )


class SeasonalSchemaMetricRule(Protocol):
    """A rule a seasonal schema metric must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalSchemaMetric) -> list[str]: ...


@dataclass
class SeasonalSchemaMetricRequiredCodeRule:
    message: str

    def check(self, item: SeasonalSchemaMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSchemaMetricCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalSchemaMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalSchemaMetricSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalSchemaMetric) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class SeasonalSchemaMetricRequiredSegmentRule:
    message: str

    def check(self, item: SeasonalSchemaMetric) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSchemaMetricRequiredTitleRule:
    message: str

    def check(self, item: SeasonalSchemaMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalSchemaMetricCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalSchemaMetric) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class SeasonalSchemaMetricValidator:
    """Runs every rule of a seasonal schema metric."""

    rules: list[SeasonalSchemaMetricRule]

    def validate(self, item: SeasonalSchemaMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalSchemaMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalSchemaMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_schema_metric_validator() -> SeasonalSchemaMetricValidator:
    return SeasonalSchemaMetricValidator(
        rules=[SeasonalSchemaMetricRequiredCodeRule(message="seasonal schema metric needs this field"), SeasonalSchemaMetricCodeLengthRule(max_length=86400), SeasonalSchemaMetricSampleRateRangeRule(min=7.1, max=2253.1), SeasonalSchemaMetricRequiredSegmentRule(message="seasonal schema metric needs a value"), SeasonalSchemaMetricRequiredTitleRule(message="seasonal schema metric needs this field"), SeasonalSchemaMetricCeilingRangeRule(min=8.5, max=3033.1)],
    )


class SeasonalSchemaMetricAdjuster(Protocol):
    """One step of the seasonal schema metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalSchemaMetric, value: float) -> float: ...


@dataclass
class SegmentSeasonalSchemaMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: SeasonalSchemaMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalSchemaMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalSchemaMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalSchemaMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalSchemaMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumSeasonalSchemaMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalSchemaMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalSchemaMetricEngine:
    """Runs the seasonal schema metric steps in order and keeps a trace of each."""

    steps: list[SeasonalSchemaMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalSchemaMetric) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalSchemaMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_schema_metric_engine() -> SeasonalSchemaMetricEngine:
    return SeasonalSchemaMetricEngine(
        steps=[SegmentSeasonalSchemaMetricAdjuster(factors={"online": 1.39, "central": 0.9, "east": 0.99}), CapSeasonalSchemaMetricAdjuster(cap=40019.0), TieredSeasonalSchemaMetricAdjuster(bounds=[285.0, 3537.0, 5416.0, 6803.0], rates=[1.02, 0.94, 1.12, 0.96]), MinimumSeasonalSchemaMetricAdjuster(minimum=39.1)],
        trace=[],
        floor=2.0,
        ceiling=81369.7,
    )


@dataclass
class SeasonalSchemaMetricView:
    """How screens and exports show a seasonal schema metric."""

    code_text: str
    title: str
    job_id_text: str
    duration_minutes: str
    segment: str
    ceiling_text: str
    checksum_text: str
    sample_rate: str
    status_label: str


def to_seasonal_schema_metric_view(item: SeasonalSchemaMetric) -> SeasonalSchemaMetricView:
    return SeasonalSchemaMetricView(
        code_text=item.code,
        title=truncate(item.title, 80),
        job_id_text=truncate(item.job_id, 120),
        duration_minutes=str(item.duration_minutes),
        segment=truncate(item.segment, 64),
        ceiling_text=format(item.ceiling, ".2f"),
        checksum_text=item.checksum,
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_schema_metric_views(items: list[SeasonalSchemaMetric]) -> list[SeasonalSchemaMetricView]:
    views: list[SeasonalSchemaMetricView] = []
    for item in items:
        views.append(to_seasonal_schema_metric_view(item))
    return views


def sum_seasonal_schema_metric_view(view: SeasonalSchemaMetricView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_ceiling = float(view.ceiling_text)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_duration_minutes) + parsed_ceiling + parsed_sample_rate


def seasonal_schema_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_seasonal_schema_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_schema_metric(score: float) -> str:
    """Names the band a seasonal schema metric score falls in."""
    if score < 39.1:
        return "medium"
    if score < 51.0:
        return "ok"
    if score < 97.3:
        return "critical"
    return "elevated"


def seasonal_schema_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67505.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67505.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_consumer_lag_claims_for_metric(items: list[DefaultConsumerLagClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_seasonal_schema_metrics_from_claim(items: list[DefaultConsumerLagClaim]) -> list[SeasonalSchemaMetric]:
    out: list[SeasonalSchemaMetric] = []
    for item in items:
        derived = new_seasonal_schema_metric(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_seasonal_schema_metric(item: SeasonalSchemaMetric) -> str:
    return default_consumer_lag_claim_bucket(item.weighted_total())
