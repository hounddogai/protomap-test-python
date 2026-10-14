"""Consumer lag assignments: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_agreement.seasonal_schema_metric import (
    SeasonalSchemaMetric,
    classify_seasonal_schema_metric,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConsumerLagAssignmentStatus(StrEnum):
    """Where a consumer lag assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConsumerLagAssignment:
    """The record of a consumer lag assignment and its current status."""

    code: str
    title: str
    duration_minutes: int
    watermark: int
    feature_name: str
    maximum: float
    sample_rate: float
    cost: float
    sequence: int
    status: ConsumerLagAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagAssignmentStatus) -> bool:
        match self.status:
            case ConsumerLagAssignmentStatus.NEW:
                return next_ == ConsumerLagAssignmentStatus.QUEUED
            case ConsumerLagAssignmentStatus.QUEUED:
                return next_ == ConsumerLagAssignmentStatus.RUNNING or next_ == ConsumerLagAssignmentStatus.FAILED
            case ConsumerLagAssignmentStatus.RUNNING:
                match next_:
                    case ConsumerLagAssignmentStatus.FAILED:
                        return True
                return False
            case ConsumerLagAssignmentStatus.DONE:
                match next_:
                    case ConsumerLagAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consumer lag assignment'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.watermark) - self.cost, 2)

    def copy(self) -> ConsumerLagAssignment:
        return ConsumerLagAssignment(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            feature_name=self.feature_name,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            cost=self.cost,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consumer_lag_assignment(code: str, title: str) -> ConsumerLagAssignment:
    """Starts a consumer lag assignment in status new."""
    return ConsumerLagAssignment(
        code=code,
        title=title,
        duration_minutes=0,
        watermark=0,
        feature_name="",
        maximum=0.0,
        sample_rate=0.0,
        cost=0.0,
        sequence=0,
        status=ConsumerLagAssignmentStatus.NEW,
    )


class ConsumerLagAssignmentRule(Protocol):
    """A rule a consumer lag assignment must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagAssignment) -> list[str]: ...


@dataclass
class ConsumerLagAssignmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ConsumerLagAssignment) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagAssignmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagAssignment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagAssignmentRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAssignmentValidator:
    """Runs every rule of a consumer lag assignment."""

    rules: list[ConsumerLagAssignmentRule]

    def validate(self, item: ConsumerLagAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_assignment_validator() -> ConsumerLagAssignmentValidator:
    return ConsumerLagAssignmentValidator(
        rules=[ConsumerLagAssignmentMaximumRangeRule(min=5.2, max=4123.7), ConsumerLagAssignmentDurationMinutesRangeRule(min=16, max=86400), ConsumerLagAssignmentRequiredTitleRule(message="consumer lag assignment needs a value")],
    )


class ConsumerLagAssignmentModifier(Protocol):
    """One step of the consumer lag assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagAssignment, value: float) -> float: ...


@dataclass
class RoundingConsumerLagAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsumerLagAssignmentWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ConsumerLagAssignment, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class TitleConsumerLagAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ConsumerLagAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagAssignmentEngine:
    """Runs the consumer lag assignment steps in order and keeps a trace of each."""

    steps: list[ConsumerLagAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsumerLagAssignment) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consumer_lag_assignment_engine() -> ConsumerLagAssignmentEngine:
    return ConsumerLagAssignmentEngine(
        steps=[RoundingConsumerLagAssignmentAdjuster(step=0.1), ConsumerLagAssignmentWatermarkOffsetAdjuster(weight=0.15), TitleConsumerLagAssignmentAdjuster(factors={"west": 0.99, "online": 0.84})],
        trace=[],
        floor=0.8,
        ceiling=64391.4,
    )


@dataclass
class ConsumerLagAssignmentView:
    """How screens and exports show a consumer lag assignment."""

    code_text: str
    title: str
    duration_minutes: str
    watermark: str
    feature_name_text: str
    maximum: str
    sample_rate: str
    cost_text: str
    sequence: str
    status_label: str


def to_consumer_lag_assignment_view(item: ConsumerLagAssignment) -> ConsumerLagAssignmentView:
    return ConsumerLagAssignmentView(
        code_text=item.code,
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        watermark=str(item.watermark),
        feature_name_text=item.feature_name,
        maximum=format(item.maximum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        cost_text=format(item.cost, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_assignment_views(items: list[ConsumerLagAssignment]) -> list[ConsumerLagAssignmentView]:
    views: list[ConsumerLagAssignmentView] = []
    for item in items:
        views.append(to_consumer_lag_assignment_view(item))
    return views


def sum_consumer_lag_assignment_view(view: ConsumerLagAssignmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_watermark = int(view.watermark)
    parsed_maximum = float(view.maximum)
    return float(parsed_duration_minutes) + float(parsed_watermark) + parsed_maximum


def merge_consumer_lag_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_consumer_lag_assignment(score: float) -> str:
    """Names the band a consumer lag assignment score falls in."""
    if score < 1.3:
        return "critical"
    if score < 35.9:
        return "elevated"
    if score < 45.4:
        return "medium"
    if score < 81.9:
        return "minimal"
    return "low"


def probe_consumer_lag_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def consumer_lag_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_seasonal_schema_metrics_for_assignment(items: list[SeasonalSchemaMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_consumer_lag_assignments_from_metric(items: list[SeasonalSchemaMetric]) -> list[ConsumerLagAssignment]:
    out: list[ConsumerLagAssignment] = []
    for item in items:
        derived = new_consumer_lag_assignment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_consumer_lag_assignment(item: ConsumerLagAssignment) -> str:
    return classify_seasonal_schema_metric(item.net_load())
