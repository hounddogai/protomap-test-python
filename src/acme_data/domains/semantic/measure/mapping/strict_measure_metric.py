"""Strict measure metrics: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class StrictMeasureMetricStatus(StrEnum):
    """Where a strict measure metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictMeasureMetric:
    """A strict measure metric as the measure team keeps it."""

    code: str
    label: str
    null_ratio: float
    archived: bool
    amount: float
    capacity: int
    owner_id: str
    budget: float
    attributes: dict[str, str]
    model_id: str
    owner_team: str
    status: StrictMeasureMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMeasureMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictMeasureMetricStatus) -> bool:
        match self.status:
            case StrictMeasureMetricStatus.PLANNED:
                return next_ == StrictMeasureMetricStatus.IN_PROGRESS or next_ == StrictMeasureMetricStatus.CANCELLED
            case StrictMeasureMetricStatus.SCHEDULED:
                return next_ == StrictMeasureMetricStatus.IN_PROGRESS or next_ == StrictMeasureMetricStatus.CANCELLED
            case StrictMeasureMetricStatus.IN_PROGRESS:
                match next_:
                    case StrictMeasureMetricStatus.CANCELLED:
                        return True
                return False
            case StrictMeasureMetricStatus.COMPLETED:
                return next_ == StrictMeasureMetricStatus.CANCELLED
        return False

    def move_to(self, next_: StrictMeasureMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict measure metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict measure metric'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(self.budget + self.amount, 2)

    def copy(self) -> StrictMeasureMetric:
        return StrictMeasureMetric(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            archived=self.archived,
            amount=self.amount,
            capacity=self.capacity,
            owner_id=self.owner_id,
            budget=self.budget,
            attributes=self.attributes,
            model_id=self.model_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_strict_measure_metric(code: str, label: str) -> StrictMeasureMetric:
    """Starts a strict measure metric in status planned."""
    return StrictMeasureMetric(
        code=code,
        label=label,
        null_ratio=0.0,
        archived=False,
        amount=0.0,
        capacity=0,
        owner_id="",
        budget=0.0,
        attributes={},
        model_id="",
        owner_team="",
        status=StrictMeasureMetricStatus.PLANNED,
    )


class StrictMeasureMetricRule(Protocol):
    """A rule a strict measure metric must pass. Check returns its problems, or none."""

    def check(self, item: StrictMeasureMetric) -> list[str]: ...


@dataclass
class StrictMeasureMetricModelIdLengthRule:
    max_length: int

    def check(self, item: StrictMeasureMetric) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMeasureMetricRequiredOwnerIdRule:
    message: str

    def check(self, item: StrictMeasureMetric) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMeasureMetricCodePrefixRule:
    prefix: str

    def check(self, item: StrictMeasureMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictMeasureMetricNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictMeasureMetric) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class StrictMeasureMetricValidator:
    """Runs every rule of a strict measure metric."""

    rules: list[StrictMeasureMetricRule]

    def validate(self, item: StrictMeasureMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMeasureMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMeasureMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_measure_metric_validator() -> StrictMeasureMetricValidator:
    return StrictMeasureMetricValidator(
        rules=[StrictMeasureMetricModelIdLengthRule(max_length=80), StrictMeasureMetricRequiredOwnerIdRule(message="strict measure metric needs a value"), StrictMeasureMetricCodePrefixRule(prefix="Q"), StrictMeasureMetricNullRatioRangeRule(min=6.3, max=4763.0)],
    )


@dataclass
class StrictMeasureMetricView:
    """How screens and exports show a strict measure metric."""

    code: str
    label_text: str
    null_ratio: str
    archived: str
    amount: str
    capacity: str
    owner_id_text: str
    budget_text: str
    model_id: str
    owner_team: str
    status_label: str


def to_strict_measure_metric_view(item: StrictMeasureMetric) -> StrictMeasureMetricView:
    return StrictMeasureMetricView(
        code=truncate(item.code, 80),
        label_text=item.label,
        null_ratio=format(item.null_ratio, ".2f"),
        archived=f"{item.archived}",
        amount=format(item.amount, ".2f"),
        capacity=str(item.capacity),
        owner_id_text=item.owner_id,
        budget_text=format(item.budget, ".2f"),
        model_id=item.model_id,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_strict_measure_metric_views(items: list[StrictMeasureMetric]) -> list[StrictMeasureMetricView]:
    views: list[StrictMeasureMetricView] = []
    for item in items:
        views.append(to_strict_measure_metric_view(item))
    return views


def sum_strict_measure_metric_view(view: StrictMeasureMetricView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_amount = float(view.amount)
    parsed_capacity = int(view.capacity)
    return parsed_null_ratio + parsed_amount + float(parsed_capacity)


def classify_strict_measure_metric(score: float) -> str:
    """Names the band a strict measure metric score falls in."""
    if score < 2.3:
        return "minimal"
    if score < 38.1:
        return "critical"
    if score < 57.9:
        return "watch"
    return "high"


def strict_measure_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def strict_measure_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76738.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76738.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_strict_measure_metric_code(code: str) -> str:
    """Puts a strict measure metric code in its canonical SMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMM-"):
        return clean
    return f"SMM-{clean.replace(' ', '-')}"
