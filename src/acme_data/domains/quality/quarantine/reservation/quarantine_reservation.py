"""Quarantine reservations: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class QuarantineReservationStatus(StrEnum):
    """Where a quarantine reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QuarantineReservation:
    """The record of a quarantine reservation and its current status."""

    code: str
    title: str
    summary: str
    batch_size: int
    rate: float
    watermark: int
    dataset_id: str
    status: QuarantineReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QuarantineReservationStatus) -> bool:
        match self.status:
            case QuarantineReservationStatus.OPEN:
                return next_ == QuarantineReservationStatus.IN_REVIEW or next_ == QuarantineReservationStatus.REOPENED
            case QuarantineReservationStatus.IN_REVIEW:
                return next_ == QuarantineReservationStatus.RESOLVED
            case QuarantineReservationStatus.RESOLVED:
                return next_ == QuarantineReservationStatus.REOPENED
            case QuarantineReservationStatus.REOPENED:
                return next_ == QuarantineReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: QuarantineReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'quarantine reservation'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.rate * float(self.watermark), 2)

    def copy(self) -> QuarantineReservation:
        return QuarantineReservation(
            code=self.code,
            title=self.title,
            summary=self.summary,
            batch_size=self.batch_size,
            rate=self.rate,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_quarantine_reservation(code: str, title: str) -> QuarantineReservation:
    """Starts a quarantine reservation in status open."""
    return QuarantineReservation(
        code=code,
        title=title,
        summary="",
        batch_size=0,
        rate=0.0,
        watermark=0,
        dataset_id="",
        status=QuarantineReservationStatus.OPEN,
    )


class QuarantineReservationRule(Protocol):
    """A rule a quarantine reservation must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineReservation) -> list[str]: ...


@dataclass
class QuarantineReservationRequiredSummaryRule:
    message: str

    def check(self, item: QuarantineReservation) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineReservationRequiredTitleRule:
    message: str

    def check(self, item: QuarantineReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QuarantineReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class QuarantineReservationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineReservation) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class QuarantineReservationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineReservation) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class QuarantineReservationRateRangeRule:
    min: float
    max: float

    def check(self, item: QuarantineReservation) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineReservationValidator:
    """Runs every rule of a quarantine reservation."""

    rules: list[QuarantineReservationRule]

    def validate(self, item: QuarantineReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_reservation_validator() -> QuarantineReservationValidator:
    return QuarantineReservationValidator(
        rules=[QuarantineReservationRequiredSummaryRule(message="quarantine reservation needs this field"), QuarantineReservationRequiredTitleRule(message="quarantine reservation needs a value"), QuarantineReservationAllowedCodeRule(allowed=["primary"]), QuarantineReservationBatchSizeRangeRule(min=80, max=1000), QuarantineReservationWatermarkRangeRule(min=16, max=16), QuarantineReservationRateRangeRule(min=6.5, max=3760.7)],
    )


def classify_quarantine_reservation(score: float) -> str:
    """Names the band a quarantine reservation score falls in."""
    if score < 83.5:
        return "critical"
    if score < 90.9:
        return "elevated"
    return "high"


def quarantine_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def quarantine_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
