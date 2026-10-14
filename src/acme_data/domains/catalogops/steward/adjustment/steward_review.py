"""Steward reviews: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class StewardReviewStatus(StrEnum):
    """Where a steward review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StewardReview:
    """The record of a steward review and its current status."""

    code: str
    label: str
    capacity: int
    quantity: int
    archived: bool
    floor_value: float
    status: StewardReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StewardReviewStatus) -> bool:
        match self.status:
            case StewardReviewStatus.CREATED:
                match next_:
                    case StewardReviewStatus.VALIDATED:
                        return True
                return False
            case StewardReviewStatus.VALIDATED:
                return next_ == StewardReviewStatus.PUBLISHED or next_ == StewardReviewStatus.RETIRED
            case StewardReviewStatus.PUBLISHED:
                match next_:
                    case StewardReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'steward review'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.capacity) + float(self.quantity), 2)

    def copy(self) -> StewardReview:
        return StewardReview(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            quantity=self.quantity,
            archived=self.archived,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_steward_review(code: str, label: str) -> StewardReview:
    """Starts a steward review in status created."""
    return StewardReview(
        code=code,
        label=label,
        capacity=0,
        quantity=0,
        archived=False,
        floor_value=0.0,
        status=StewardReviewStatus.CREATED,
    )


class StewardReviewRule(Protocol):
    """A rule a steward review must pass. Check returns its problems, or none."""

    def check(self, item: StewardReview) -> list[str]: ...


@dataclass
class StewardReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StewardReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class StewardReviewLabelLengthRule:
    max_length: int

    def check(self, item: StewardReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardReviewArchivedGuardRule:
    limit: int

    def check(self, item: StewardReview) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class StewardReviewFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: StewardReview) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class StewardReviewValidator:
    """Runs every rule of a steward review."""

    rules: list[StewardReviewRule]

    def validate(self, item: StewardReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_review_validator() -> StewardReviewValidator:
    return StewardReviewValidator(
        rules=[StewardReviewAllowedCodeRule(allowed=["manual", "regional", "adaptive"]), StewardReviewLabelLengthRule(max_length=1000), StewardReviewArchivedGuardRule(limit=64), StewardReviewFloorValueRangeRule(min=5.4, max=4457.3)],
    )


def merge_steward_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def steward_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def steward_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def steward_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15070.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15070.0:
            break
        spent += amount
        accepted += 1
    return accepted
