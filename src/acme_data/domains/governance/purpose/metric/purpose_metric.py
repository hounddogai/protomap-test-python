"""Purpose metrics: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PurposeMetricStatus(StrEnum):
    """Where a purpose metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PurposeMetric:
    """One purpose metric, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    partition: str
    cost: float
    unit: str
    grace_days: int
    country: str
    status: PurposeMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PurposeMetricStatus) -> bool:
        match self.status:
            case PurposeMetricStatus.PLANNED:
                return next_ == PurposeMetricStatus.COMPLETED or next_ == PurposeMetricStatus.CANCELLED
            case PurposeMetricStatus.SCHEDULED:
                match next_:
                    case PurposeMetricStatus.IN_PROGRESS | PurposeMetricStatus.CANCELLED:
                        return True
                return False
            case PurposeMetricStatus.IN_PROGRESS:
                match next_:
                    case PurposeMetricStatus.CANCELLED:
                        return True
                return False
            case PurposeMetricStatus.COMPLETED:
                return next_ == PurposeMetricStatus.CANCELLED
        return False

    def move_to(self, next_: PurposeMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(float(self.schema_version) + float(self.grace_days), 2)

    def copy(self) -> PurposeMetric:
        return PurposeMetric(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            partition=self.partition,
            cost=self.cost,
            unit=self.unit,
            grace_days=self.grace_days,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_purpose_metric(code: str, title: str) -> PurposeMetric:
    """Starts a purpose metric in status planned."""
    return PurposeMetric(
        code=code,
        title=title,
        schema_version=0,
        partition="",
        cost=0.0,
        unit="",
        grace_days=0,
        country="",
        status=PurposeMetricStatus.PLANNED,
    )


class PurposeMetricRule(Protocol):
    """A rule a purpose metric must pass. Check returns its problems, or none."""

    def check(self, item: PurposeMetric) -> list[str]: ...


@dataclass
class PurposeMetricPartitionLengthRule:
    max_length: int

    def check(self, item: PurposeMetric) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeMetricCodePrefixRule:
    prefix: str

    def check(self, item: PurposeMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeMetricUnitLengthRule:
    max_length: int

    def check(self, item: PurposeMetric) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeMetricValidator:
    """Runs every rule of a purpose metric."""

    rules: list[PurposeMetricRule]

    def validate(self, item: PurposeMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_metric_validator() -> PurposeMetricValidator:
    return PurposeMetricValidator(
        rules=[PurposeMetricPartitionLengthRule(max_length=64), PurposeMetricCodePrefixRule(prefix="OPS"), PurposeMetricUnitLengthRule(max_length=80)],
    )


def merge_purpose_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_purpose_metric_code(code: str) -> str:
    """Puts a purpose metric code in its canonical PM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PM-"):
        return clean
    return f"PM-{clean.replace(' ', '-')}"


def purpose_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def purpose_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
