"""Metric adjustments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class MetricAdjustmentStatus(StrEnum):
    """Where a metric adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MetricAdjustment:
    """A metric adjustment as the metric team keeps it."""

    code: str
    name: str
    timezone: str
    freshness_hours: int
    score: float
    accuracy: float
    attributes: dict[str, str]
    status: MetricAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MetricAdjustmentStatus) -> bool:
        match self.status:
            case MetricAdjustmentStatus.DRAFT:
                return next_ == MetricAdjustmentStatus.ACTIVE or next_ == MetricAdjustmentStatus.SUSPENDED
            case MetricAdjustmentStatus.PENDING:
                return next_ == MetricAdjustmentStatus.ACTIVE
            case MetricAdjustmentStatus.ACTIVE:
                return next_ == MetricAdjustmentStatus.SUSPENDED
            case MetricAdjustmentStatus.SUSPENDED:
                return next_ == MetricAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: MetricAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.accuracy - float(self.freshness_hours), 2)

    def copy(self) -> MetricAdjustment:
        return MetricAdjustment(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            freshness_hours=self.freshness_hours,
            score=self.score,
            accuracy=self.accuracy,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_metric_adjustment(code: str, name: str) -> MetricAdjustment:
    """Starts a metric adjustment in status draft."""
    return MetricAdjustment(
        code=code,
        name=name,
        timezone="",
        freshness_hours=0,
        score=0.0,
        accuracy=0.0,
        attributes={},
        status=MetricAdjustmentStatus.DRAFT,
    )


class MetricAdjustmentRule(Protocol):
    """A rule a metric adjustment must pass. Check returns its problems, or none."""

    def check(self, item: MetricAdjustment) -> list[str]: ...


@dataclass
class MetricAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: MetricAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricAdjustmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: MetricAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class MetricAdjustmentRequiredTimezoneRule:
    message: str

    def check(self, item: MetricAdjustment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: MetricAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricAdjustmentRequiredNameRule:
    message: str

    def check(self, item: MetricAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: MetricAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricAdjustmentValidator:
    """Runs every rule of a metric adjustment."""

    rules: list[MetricAdjustmentRule]

    def validate(self, item: MetricAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_adjustment_validator() -> MetricAdjustmentValidator:
    return MetricAdjustmentValidator(
        rules=[MetricAdjustmentRequiredCodeRule(message="metric adjustment needs a value"), MetricAdjustmentAllowedNameRule(allowed=["lenient", "legacy"]), MetricAdjustmentRequiredTimezoneRule(message="metric adjustment needs an entry"), MetricAdjustmentCodeLengthRule(max_length=3600), MetricAdjustmentRequiredNameRule(message="metric adjustment needs a value"), MetricAdjustmentNameLengthRule(max_length=120)],
    )


class MetricAdjustmentAdjuster(Protocol):
    """One step of the metric adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricAdjustment, value: float) -> float: ...


@dataclass
class PercentMetricAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MetricAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMetricAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMetricAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MetricAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MetricAdjustmentAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: MetricAdjustment, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapMetricAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MetricAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MetricAdjustmentEngine:
    """Runs the metric adjustment steps in order and keeps a trace of each."""

    steps: list[MetricAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MetricAdjustment) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MetricAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_metric_adjustment_engine(flags: Registry) -> MetricAdjustmentEngine:
    return MetricAdjustmentEngine(
        steps=[PercentMetricAdjustmentAdjuster(percent=-10.0), MinimumMetricAdjustmentAdjuster(minimum=20.4), FlaggedMetricAdjustmentAdjuster(flags=flags, flag="metric-adjustment-rolling", percent=-4.6), MetricAdjustmentAccuracyOffsetAdjuster(weight=1.46), CapMetricAdjustmentAdjuster(cap=22615.0)],
        trace=[],
        floor=1.9,
        ceiling=40933.0,
    )


@dataclass
class MetricAdjustmentView:
    """How screens and exports show a metric adjustment."""

    code: str
    name: str
    timezone: str
    freshness_hours: str
    score: str
    accuracy_text: str
    status_label: str


def to_metric_adjustment_view(item: MetricAdjustment) -> MetricAdjustmentView:
    return MetricAdjustmentView(
        code=item.code,
        name=item.name,
        timezone=item.timezone,
        freshness_hours=str(item.freshness_hours),
        score=format(item.score, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_metric_adjustment_views(items: list[MetricAdjustment]) -> list[MetricAdjustmentView]:
    views: list[MetricAdjustmentView] = []
    for item in items:
        views.append(to_metric_adjustment_view(item))
    return views


def sum_metric_adjustment_view(view: MetricAdjustmentView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_score = float(view.score)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_freshness_hours) + parsed_score + parsed_accuracy


def classify_metric_adjustment(score: float) -> str:
    """Names the band a metric adjustment score falls in."""
    if score < 22.5:
        return "minimal"
    if score < 28.3:
        return "high"
    if score < 44.6:
        return "low"
    return "watch"


def metric_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def metric_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
