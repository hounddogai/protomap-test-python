"""Fallback steward estimates: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FallbackStewardEstimateStatus(StrEnum):
    """Where a fallback steward estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackStewardEstimate:
    """The record of a fallback steward estimate and its current status."""

    code: str
    label: str
    reviewer: str
    partition: str
    segment: str
    score: float
    status: FallbackStewardEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardEstimateStatus) -> bool:
        match self.status:
            case FallbackStewardEstimateStatus.DRAFT:
                return next_ == FallbackStewardEstimateStatus.SUSPENDED or next_ == FallbackStewardEstimateStatus.CLOSED
            case FallbackStewardEstimateStatus.PENDING:
                match next_:
                    case FallbackStewardEstimateStatus.CLOSED:
                        return True
                return False
            case FallbackStewardEstimateStatus.ACTIVE:
                return next_ == FallbackStewardEstimateStatus.SUSPENDED or next_ == FallbackStewardEstimateStatus.CLOSED
            case FallbackStewardEstimateStatus.SUSPENDED:
                return next_ == FallbackStewardEstimateStatus.CLOSED
        return False

    def move_to(self, next_: FallbackStewardEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback steward estimate'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> FallbackStewardEstimate:
        return FallbackStewardEstimate(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            partition=self.partition,
            segment=self.segment,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_steward_estimate(code: str, label: str) -> FallbackStewardEstimate:
    """Starts a fallback steward estimate in status draft."""
    return FallbackStewardEstimate(
        code=code,
        label=label,
        reviewer="",
        partition="",
        segment="",
        score=0.0,
        status=FallbackStewardEstimateStatus.DRAFT,
    )


class FallbackStewardEstimateRule(Protocol):
    """A rule a fallback steward estimate must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStewardEstimate) -> list[str]: ...


@dataclass
class FallbackStewardEstimateScoreRangeRule:
    min: float
    max: float

    def check(self, item: FallbackStewardEstimate) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class FallbackStewardEstimateLabelLengthRule:
    max_length: int

    def check(self, item: FallbackStewardEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardEstimateReviewerLengthRule:
    max_length: int

    def check(self, item: FallbackStewardEstimate) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStewardEstimateRequiredCodeRule:
    message: str

    def check(self, item: FallbackStewardEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStewardEstimateRequiredReviewerRule:
    message: str

    def check(self, item: FallbackStewardEstimate) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStewardEstimateValidator:
    """Runs every rule of a fallback steward estimate."""

    rules: list[FallbackStewardEstimateRule]

    def validate(self, item: FallbackStewardEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackStewardEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStewardEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_steward_estimate_validator() -> FallbackStewardEstimateValidator:
    return FallbackStewardEstimateValidator(
        rules=[FallbackStewardEstimateScoreRangeRule(min=7.3, max=164.1), FallbackStewardEstimateLabelLengthRule(max_length=64), FallbackStewardEstimateReviewerLengthRule(max_length=32), FallbackStewardEstimateRequiredCodeRule(message="fallback steward estimate needs a value"), FallbackStewardEstimateRequiredReviewerRule(message="fallback steward estimate needs an entry")],
    )


def fallback_steward_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_steward_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_fallback_steward_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
