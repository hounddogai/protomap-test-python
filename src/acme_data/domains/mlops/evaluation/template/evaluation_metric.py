"""Evaluation metrics: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class EvaluationMetricStatus(StrEnum):
    """Where a evaluation metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class EvaluationMetric:
    """A evaluation metric. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    visible: bool
    active: bool
    reviewer: str
    accuracy: float
    label: str
    description: str
    freshness_hours: int
    partition: str
    status: EvaluationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: EvaluationMetricStatus) -> bool:
        match self.status:
            case EvaluationMetricStatus.CREATED:
                return next_ == EvaluationMetricStatus.PUBLISHED or next_ == EvaluationMetricStatus.RETIRED
            case EvaluationMetricStatus.VALIDATED:
                return next_ == EvaluationMetricStatus.PUBLISHED or next_ == EvaluationMetricStatus.RETIRED
            case EvaluationMetricStatus.PUBLISHED:
                return next_ == EvaluationMetricStatus.RETIRED
        return False

    def move_to(self, next_: EvaluationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.accuracy * float(self.retries), 2)

    def copy(self) -> EvaluationMetric:
        return EvaluationMetric(
            code=self.code,
            name=self.name,
            retries=self.retries,
            visible=self.visible,
            active=self.active,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            label=self.label,
            description=self.description,
            freshness_hours=self.freshness_hours,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_evaluation_metric(code: str, name: str) -> EvaluationMetric:
    """Starts a evaluation metric in status created."""
    return EvaluationMetric(
        code=code,
        name=name,
        retries=0,
        visible=False,
        active=False,
        reviewer="",
        accuracy=0.0,
        label="",
        description="",
        freshness_hours=0,
        partition="",
        status=EvaluationMetricStatus.CREATED,
    )


class EvaluationMetricRule(Protocol):
    """A rule a evaluation metric must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationMetric) -> list[str]: ...


@dataclass
class EvaluationMetricAllowedNameRule:
    allowed: list[str]

    def check(self, item: EvaluationMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class EvaluationMetricRequiredNameRule:
    message: str

    def check(self, item: EvaluationMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationMetricRetriesRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationMetric) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationMetricFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationMetric) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationMetricLabelLengthRule:
    max_length: int

    def check(self, item: EvaluationMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationMetricRequiredReviewerRule:
    message: str

    def check(self, item: EvaluationMetric) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationMetricValidator:
    """Runs every rule of a evaluation metric."""

    rules: list[EvaluationMetricRule]

    def validate(self, item: EvaluationMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_metric_validator() -> EvaluationMetricValidator:
    return EvaluationMetricValidator(
        rules=[EvaluationMetricAllowedNameRule(allowed=[]), EvaluationMetricRequiredNameRule(message="evaluation metric needs this field"), EvaluationMetricRetriesRangeRule(min=120, max=255), EvaluationMetricFreshnessHoursRangeRule(min=32, max=120), EvaluationMetricLabelLengthRule(max_length=3600), EvaluationMetricRequiredReviewerRule(message="evaluation metric needs this field")],
    )


@dataclass
class EvaluationMetricView:
    """How screens and exports show a evaluation metric."""

    code: str
    name: str
    retries_text: str
    visible: str
    active: str
    reviewer_text: str
    accuracy: str
    label_text: str
    description: str
    freshness_hours_text: str
    partition_text: str
    status_label: str


def to_evaluation_metric_view(item: EvaluationMetric) -> EvaluationMetricView:
    return EvaluationMetricView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 80),
        retries_text=str(item.retries),
        visible=f"{item.visible}",
        active=f"{item.active}",
        reviewer_text=truncate(item.reviewer, 80),
        accuracy=format(item.accuracy, ".2f"),
        label_text=item.label,
        description=truncate(item.description, 80),
        freshness_hours_text=str(item.freshness_hours),
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_metric_views(items: list[EvaluationMetric]) -> list[EvaluationMetricView]:
    views: list[EvaluationMetricView] = []
    for item in items:
        views.append(to_evaluation_metric_view(item))
    return views


def sum_evaluation_metric_view(view: EvaluationMetricView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_accuracy = float(view.accuracy)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_retries) + parsed_accuracy + float(parsed_freshness_hours)


def evaluation_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def evaluation_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def evaluation_metric_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_evaluation_metric(score: float) -> str:
    """Names the band a evaluation metric score falls in."""
    if score < 69.0:
        return "watch"
    if score < 82.2:
        return "medium"
    return "low"
