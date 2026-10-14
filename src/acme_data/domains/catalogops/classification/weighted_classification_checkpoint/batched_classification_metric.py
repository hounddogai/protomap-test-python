"""Batched classification metrics: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedClassificationMetricStatus(StrEnum):
    """Where a batched classification metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedClassificationMetric:
    """A batched classification metric. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    currency: str
    revision: int
    updated_at: int
    margin: float
    accuracy: float
    status: BatchedClassificationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedClassificationMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedClassificationMetricStatus) -> bool:
        match self.status:
            case BatchedClassificationMetricStatus.NEW:
                return next_ == BatchedClassificationMetricStatus.RUNNING or next_ == BatchedClassificationMetricStatus.DONE
            case BatchedClassificationMetricStatus.QUEUED:
                return next_ == BatchedClassificationMetricStatus.RUNNING or next_ == BatchedClassificationMetricStatus.FAILED
            case BatchedClassificationMetricStatus.RUNNING:
                match next_:
                    case BatchedClassificationMetricStatus.DONE | BatchedClassificationMetricStatus.FAILED:
                        return True
                return False
            case BatchedClassificationMetricStatus.DONE:
                return next_ == BatchedClassificationMetricStatus.FAILED
        return False

    def move_to(self, next_: BatchedClassificationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched classification metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'batched classification metric'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.accuracy - float(self.ends_at), 2)

    def copy(self) -> BatchedClassificationMetric:
        return BatchedClassificationMetric(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            currency=self.currency,
            revision=self.revision,
            updated_at=self.updated_at,
            margin=self.margin,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_classification_metric(code: str, title: str) -> BatchedClassificationMetric:
    """Starts a batched classification metric in status new."""
    return BatchedClassificationMetric(
        code=code,
        title=title,
        ends_at=0,
        currency="",
        revision=0,
        updated_at=0,
        margin=0.0,
        accuracy=0.0,
        status=BatchedClassificationMetricStatus.NEW,
    )


class BatchedClassificationMetricRule(Protocol):
    """A rule a batched classification metric must pass. Check returns its problems, or none."""

    def check(self, item: BatchedClassificationMetric) -> list[str]: ...


@dataclass
class BatchedClassificationMetricAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: BatchedClassificationMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is missing"]
        return []


@dataclass
class BatchedClassificationMetricCodeLengthRule:
    max_length: int

    def check(self, item: BatchedClassificationMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedClassificationMetricRequiredCurrencyRule:
    message: str

    def check(self, item: BatchedClassificationMetric) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedClassificationMetricValidator:
    """Runs every rule of a batched classification metric."""

    rules: list[BatchedClassificationMetricRule]

    def validate(self, item: BatchedClassificationMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedClassificationMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedClassificationMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_classification_metric_validator() -> BatchedClassificationMetricValidator:
    return BatchedClassificationMetricValidator(
        rules=[BatchedClassificationMetricAllowedCurrencyRule(allowed=["scheduled"]), BatchedClassificationMetricCodeLengthRule(max_length=255), BatchedClassificationMetricRequiredCurrencyRule(message="batched classification metric needs a value")],
    )


class BatchedClassificationMetricModifier(Protocol):
    """One step of the batched classification metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedClassificationMetric, value: float) -> float: ...


@dataclass
class TitleBatchedClassificationMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedClassificationMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedClassificationMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedClassificationMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedClassificationMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedClassificationMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedClassificationMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedClassificationMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedClassificationMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedClassificationMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedClassificationMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedClassificationMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedClassificationMetricEngine:
    """Runs the batched classification metric steps in order and keeps a trace of each."""

    steps: list[BatchedClassificationMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedClassificationMetric) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedClassificationMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_classification_metric_engine(flags: Registry) -> BatchedClassificationMetricEngine:
    return BatchedClassificationMetricEngine(
        steps=[TitleBatchedClassificationMetricAdjuster(factors={"central": 1.39, "south": 1.37}), FlaggedBatchedClassificationMetricAdjuster(flags=flags, flag="batched-classification-metric-default", percent=1.9), CapBatchedClassificationMetricAdjuster(cap=44423.0), TieredBatchedClassificationMetricAdjuster(bounds=[854.0, 3821.0, 4060.0, 5774.0], rates=[1.15, 1.15, 1.15, 1.15]), RoundingBatchedClassificationMetricAdjuster(step=0.1), MinimumBatchedClassificationMetricAdjuster(minimum=49.9)],
        trace=[],
        floor=0.6,
        ceiling=90278.0,
    )


@dataclass
class BatchedClassificationMetricView:
    """How screens and exports show a batched classification metric."""

    code: str
    title: str
    ends_at: str
    currency_text: str
    revision: str
    updated_at_text: str
    margin: str
    accuracy: str
    status_label: str


def to_batched_classification_metric_view(item: BatchedClassificationMetric) -> BatchedClassificationMetricView:
    return BatchedClassificationMetricView(
        code=item.code,
        title=item.title,
        ends_at=str(item.ends_at),
        currency_text=item.currency,
        revision=str(item.revision),
        updated_at_text=str(item.updated_at),
        margin=format(item.margin, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_classification_metric_views(
    items: list[BatchedClassificationMetric],
) -> list[BatchedClassificationMetricView]:
    views: list[BatchedClassificationMetricView] = []
    for item in items:
        views.append(to_batched_classification_metric_view(item))
    return views


def sum_batched_classification_metric_view(view: BatchedClassificationMetricView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_revision = int(view.revision)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_ends_at) + float(parsed_revision) + float(parsed_updated_at)


def batched_classification_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_batched_classification_metric_code(code: str) -> str:
    """Puts a batched classification metric code in its canonical BCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCM-"):
        return clean
    return f"BCM-{clean.replace(' ', '-')}"


def classify_batched_classification_metric(score: float) -> str:
    """Names the band a batched classification metric score falls in."""
    if score < 5.2:
        return "critical"
    if score < 66.2:
        return "high"
    if score < 69.6:
        return "medium"
    return "minimal"
