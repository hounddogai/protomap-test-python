"""Consumer lag metrics: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.batch.primary_topic_reservation import PrimaryTopicReservation
from acme_data.domains.streaming.topic.batch.rolling_topic_plan import rolling_topic_plan_bucket
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ConsumerLagMetricStatus(StrEnum):
    """Where a consumer lag metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsumerLagMetric:
    """A consumer lag metric as the consumer lag team keeps it."""

    code: str
    label: str
    phone: str
    version: int
    priority: int
    quantity: int
    unit: str
    external_ref: str
    owner_team: str
    model_id: str
    status: ConsumerLagMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagMetricStatus) -> bool:
        match self.status:
            case ConsumerLagMetricStatus.OPEN:
                return next_ == ConsumerLagMetricStatus.REOPENED or next_ == ConsumerLagMetricStatus.ARCHIVED
            case ConsumerLagMetricStatus.IN_REVIEW:
                match next_:
                    case ConsumerLagMetricStatus.RESOLVED:
                        return True
                return False
            case ConsumerLagMetricStatus.RESOLVED:
                return next_ == ConsumerLagMetricStatus.ARCHIVED
            case ConsumerLagMetricStatus.REOPENED:
                match next_:
                    case ConsumerLagMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(float(self.quantity) - float(self.priority), 2)

    def copy(self) -> ConsumerLagMetric:
        return ConsumerLagMetric(
            code=self.code,
            label=self.label,
            phone=self.phone,
            version=self.version,
            priority=self.priority,
            quantity=self.quantity,
            unit=self.unit,
            external_ref=self.external_ref,
            owner_team=self.owner_team,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_consumer_lag_metric(code: str, label: str) -> ConsumerLagMetric:
    """Starts a consumer lag metric in status open."""
    return ConsumerLagMetric(
        code=code,
        label=label,
        phone="",
        version=0,
        priority=0,
        quantity=0,
        unit="",
        external_ref="",
        owner_team="",
        model_id="",
        status=ConsumerLagMetricStatus.OPEN,
    )


class ConsumerLagMetricRule(Protocol):
    """A rule a consumer lag metric must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagMetric) -> list[str]: ...


@dataclass
class ConsumerLagMetricLabelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagMetricRequiredPhoneRule:
    message: str

    def check(self, item: ConsumerLagMetric) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagMetricRequiredLabelRule:
    message: str

    def check(self, item: ConsumerLagMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagMetricPhoneLengthRule:
    max_length: int

    def check(self, item: ConsumerLagMetric) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagMetricValidator:
    """Runs every rule of a consumer lag metric."""

    rules: list[ConsumerLagMetricRule]

    def validate(self, item: ConsumerLagMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_metric_validator() -> ConsumerLagMetricValidator:
    return ConsumerLagMetricValidator(
        rules=[ConsumerLagMetricLabelLengthRule(max_length=255), ConsumerLagMetricRequiredPhoneRule(message="consumer lag metric needs a value"), ConsumerLagMetricRequiredLabelRule(message="consumer lag metric needs this field"), ConsumerLagMetricPhoneLengthRule(max_length=1000)],
    )


class ConsumerLagMetricAdjuster(Protocol):
    """One step of the consumer lag metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagMetric, value: float) -> float: ...


@dataclass
class MinimumConsumerLagMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConsumerLagMetricPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ConsumerLagMetric, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class RoundingConsumerLagMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsumerLagMetricEngine:
    """Runs the consumer lag metric steps in order and keeps a trace of each."""

    steps: list[ConsumerLagMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsumerLagMetric) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consumer_lag_metric_engine() -> ConsumerLagMetricEngine:
    return ConsumerLagMetricEngine(
        steps=[MinimumConsumerLagMetricAdjuster(minimum=36.2), ConsumerLagMetricPriorityOffsetAdjuster(weight=1.39), RoundingConsumerLagMetricAdjuster(step=0.5)],
        trace=[],
        floor=0.4,
        ceiling=41384.8,
    )


@dataclass
class ConsumerLagMetricView:
    """How screens and exports show a consumer lag metric."""

    code: str
    label: str
    phone: str
    version: str
    priority: str
    quantity: str
    unit: str
    external_ref: str
    owner_team: str
    model_id_text: str
    status_label: str


def to_consumer_lag_metric_view(item: ConsumerLagMetric) -> ConsumerLagMetricView:
    return ConsumerLagMetricView(
        code=truncate(item.code, 64),
        label=item.label,
        phone=item.phone,
        version=str(item.version),
        priority=str(item.priority),
        quantity=str(item.quantity),
        unit=truncate(item.unit, 40),
        external_ref=item.external_ref,
        owner_team=truncate(item.owner_team, 120),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_metric_views(items: list[ConsumerLagMetric]) -> list[ConsumerLagMetricView]:
    views: list[ConsumerLagMetricView] = []
    for item in items:
        views.append(to_consumer_lag_metric_view(item))
    return views


def sum_consumer_lag_metric_view(view: ConsumerLagMetricView) -> float:
    parsed_version = int(view.version)
    parsed_priority = int(view.priority)
    parsed_quantity = int(view.quantity)
    return float(parsed_version) + float(parsed_priority) + float(parsed_quantity)


def consumer_lag_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29479.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29479.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_consumer_lag_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_topic_reservations_for_metric(items: list[PrimaryTopicReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_consumer_lag_metrics_from_reservation(items: list[PrimaryTopicReservation]) -> list[ConsumerLagMetric]:
    out: list[ConsumerLagMetric] = []
    for item in items:
        derived = new_consumer_lag_metric(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_consumer_lag_metric(item: ConsumerLagMetric) -> str:
    return rolling_topic_plan_bucket(item.effective_load())
