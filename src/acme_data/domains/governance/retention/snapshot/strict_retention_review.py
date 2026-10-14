"""Strict retention reviews: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class StrictRetentionReviewStatus(StrEnum):
    """Where a strict retention review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictRetentionReview:
    """One strict retention review, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    phone: str
    feature_name: str
    floor_value: float
    status: StrictRetentionReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictRetentionReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictRetentionReviewStatus) -> bool:
        match self.status:
            case StrictRetentionReviewStatus.OPEN:
                return next_ == StrictRetentionReviewStatus.RESOLVED or next_ == StrictRetentionReviewStatus.ARCHIVED
            case StrictRetentionReviewStatus.IN_REVIEW:
                return next_ == StrictRetentionReviewStatus.REOPENED
            case StrictRetentionReviewStatus.RESOLVED:
                match next_:
                    case StrictRetentionReviewStatus.REOPENED | StrictRetentionReviewStatus.ARCHIVED:
                        return True
                return False
            case StrictRetentionReviewStatus.REOPENED:
                return next_ == StrictRetentionReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictRetentionReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict retention review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(self.budget * self.floor_value, 2)

    def copy(self) -> StrictRetentionReview:
        return StrictRetentionReview(
            code=self.code,
            label=self.label,
            budget=self.budget,
            phone=self.phone,
            feature_name=self.feature_name,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_retention_review(code: str, label: str) -> StrictRetentionReview:
    """Starts a strict retention review in status open."""
    return StrictRetentionReview(
        code=code,
        label=label,
        budget=0.0,
        phone="",
        feature_name="",
        floor_value=0.0,
        status=StrictRetentionReviewStatus.OPEN,
    )


class StrictRetentionReviewModifier(Protocol):
    """One step of the strict retention review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictRetentionReview, value: float) -> float: ...


@dataclass
class StrictRetentionReviewBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: StrictRetentionReview, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class FlaggedStrictRetentionReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictRetentionReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictRetentionReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictRetentionReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictRetentionReviewEngine:
    """Runs the strict retention review steps in order and keeps a trace of each."""

    steps: list[StrictRetentionReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictRetentionReview) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictRetentionReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_retention_review_engine(flags: Registry) -> StrictRetentionReviewEngine:
    return StrictRetentionReviewEngine(
        steps=[StrictRetentionReviewBudgetOffsetAdjuster(weight=0.61), FlaggedStrictRetentionReviewAdjuster(flags=flags, flag="strict-retention-review-strict", percent=-0.7), TieredStrictRetentionReviewAdjuster(bounds=[3344.0, 8715.0, 9800.0], rates=[1.09, 1.12, 0.98])],
        trace=[],
        floor=3.2,
        ceiling=70322.7,
    )


def merge_strict_retention_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_retention_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
