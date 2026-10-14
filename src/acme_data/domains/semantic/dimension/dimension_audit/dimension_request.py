"""Dimension requests: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DimensionRequestStatus(StrEnum):
    """Where a dimension request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionRequest:
    """One dimension request, with what the planners need to act on it."""

    code: str
    label: str
    threshold: float
    locale: str
    duration_minutes: int
    status: DimensionRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionRequestStatus) -> bool:
        match self.status:
            case DimensionRequestStatus.PLANNED:
                return next_ == DimensionRequestStatus.COMPLETED or next_ == DimensionRequestStatus.CANCELLED
            case DimensionRequestStatus.SCHEDULED:
                return next_ == DimensionRequestStatus.COMPLETED
            case DimensionRequestStatus.IN_PROGRESS:
                match next_:
                    case DimensionRequestStatus.COMPLETED | DimensionRequestStatus.CANCELLED:
                        return True
                return False
            case DimensionRequestStatus.COMPLETED:
                match next_:
                    case DimensionRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_load(self) -> float:
        return round(self.threshold + float(self.duration_minutes), 2)

    def copy(self) -> DimensionRequest:
        return DimensionRequest(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            locale=self.locale,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_dimension_request(code: str, label: str) -> DimensionRequest:
    """Starts a dimension request in status planned."""
    return DimensionRequest(
        code=code,
        label=label,
        threshold=0.0,
        locale="",
        duration_minutes=0,
        status=DimensionRequestStatus.PLANNED,
    )


class DimensionRequestRule(Protocol):
    """A rule a dimension request must pass. Check returns its problems, or none."""

    def check(self, item: DimensionRequest) -> list[str]: ...


@dataclass
class DimensionRequestCodeLengthRule:
    max_length: int

    def check(self, item: DimensionRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionRequestLocaleLengthRule:
    max_length: int

    def check(self, item: DimensionRequest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionRequestRequiredCodeRule:
    message: str

    def check(self, item: DimensionRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionRequestLabelLengthRule:
    max_length: int

    def check(self, item: DimensionRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionRequestDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: DimensionRequest) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class DimensionRequestValidator:
    """Runs every rule of a dimension request."""

    rules: list[DimensionRequestRule]

    def validate(self, item: DimensionRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_request_validator() -> DimensionRequestValidator:
    return DimensionRequestValidator(
        rules=[DimensionRequestCodeLengthRule(max_length=16), DimensionRequestLocaleLengthRule(max_length=255), DimensionRequestRequiredCodeRule(message="dimension request needs this field"), DimensionRequestLabelLengthRule(max_length=3600), DimensionRequestDurationMinutesRangeRule(min=16, max=86400)],
    )


def dimension_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_dimension_request(score: float) -> str:
    """Names the band a dimension request score falls in."""
    if score < 28.0:
        return "minimal"
    if score < 60.9:
        return "high"
    return "watch"
