"""Connector estimates: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class ConnectorEstimateStatus(StrEnum):
    """Where a connector estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorEstimate:
    """One connector estimate, with what the planners need to act on it."""

    code: str
    name: str
    floor_value: float
    reviewer: str
    rate: float
    external_ref: str
    null_ratio: float
    minimum: float
    status: ConnectorEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorEstimateStatus) -> bool:
        match self.status:
            case ConnectorEstimateStatus.NEW:
                match next_:
                    case ConnectorEstimateStatus.QUEUED | ConnectorEstimateStatus.DONE:
                        return True
                return False
            case ConnectorEstimateStatus.QUEUED:
                match next_:
                    case ConnectorEstimateStatus.DONE:
                        return True
                return False
            case ConnectorEstimateStatus.RUNNING:
                match next_:
                    case ConnectorEstimateStatus.DONE:
                        return True
                return False
            case ConnectorEstimateStatus.DONE:
                return next_ == ConnectorEstimateStatus.FAILED
        return False

    def move_to(self, next_: ConnectorEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(self.rate + self.minimum, 2)

    def copy(self) -> ConnectorEstimate:
        return ConnectorEstimate(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            reviewer=self.reviewer,
            rate=self.rate,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_estimate(code: str, name: str) -> ConnectorEstimate:
    """Starts a connector estimate in status new."""
    return ConnectorEstimate(
        code=code,
        name=name,
        floor_value=0.0,
        reviewer="",
        rate=0.0,
        external_ref="",
        null_ratio=0.0,
        minimum=0.0,
        status=ConnectorEstimateStatus.NEW,
    )


class ConnectorEstimateRule(Protocol):
    """A rule a connector estimate must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorEstimate) -> list[str]: ...


@dataclass
class ConnectorEstimateRateRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorEstimate) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ConnectorEstimateAllowedNameRule:
    allowed: list[str]

    def check(self, item: ConnectorEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class ConnectorEstimateRequiredCodeRule:
    message: str

    def check(self, item: ConnectorEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorEstimateValidator:
    """Runs every rule of a connector estimate."""

    rules: list[ConnectorEstimateRule]

    def validate(self, item: ConnectorEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_estimate_validator() -> ConnectorEstimateValidator:
    return ConnectorEstimateValidator(
        rules=[ConnectorEstimateRateRangeRule(min=3.3, max=1549.9), ConnectorEstimateAllowedNameRule(allowed=["scheduled", "tiered", "default"]), ConnectorEstimateRequiredCodeRule(message="connector estimate needs this field")],
    )


@dataclass
class ConnectorEstimateView:
    """How screens and exports show a connector estimate."""

    code_text: str
    name: str
    floor_value: str
    reviewer: str
    rate: str
    external_ref: str
    null_ratio: str
    minimum: str
    status_label: str


def to_connector_estimate_view(item: ConnectorEstimate) -> ConnectorEstimateView:
    return ConnectorEstimateView(
        code_text=item.code,
        name=truncate(item.name, 80),
        floor_value=format(item.floor_value, ".2f"),
        reviewer=item.reviewer,
        rate=format(item.rate, ".2f"),
        external_ref=item.external_ref,
        null_ratio=format(item.null_ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_connector_estimate_views(items: list[ConnectorEstimate]) -> list[ConnectorEstimateView]:
    views: list[ConnectorEstimateView] = []
    for item in items:
        views.append(to_connector_estimate_view(item))
    return views


def sum_connector_estimate_view(view: ConnectorEstimateView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_rate = float(view.rate)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_floor_value + parsed_rate + parsed_null_ratio


def connector_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def connector_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43995.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43995.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_connector_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_connector_estimate(score: float) -> str:
    """Names the band a connector estimate score falls in."""
    if score < 5.4:
        return "elevated"
    if score < 16.3:
        return "watch"
    if score < 91.9:
        return "high"
    if score < 94.0:
        return "critical"
    return "low"
