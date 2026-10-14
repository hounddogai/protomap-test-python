"""Dimension reviews: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DimensionReviewStatus(StrEnum):
    """Where a dimension review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DimensionReview:
    """A dimension review. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    limit: int
    margin: float
    owner_id: str
    status: DimensionReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionReviewStatus) -> bool:
        match self.status:
            case DimensionReviewStatus.CREATED:
                match next_:
                    case DimensionReviewStatus.VALIDATED | DimensionReviewStatus.RETIRED:
                        return True
                return False
            case DimensionReviewStatus.VALIDATED:
                match next_:
                    case DimensionReviewStatus.PUBLISHED | DimensionReviewStatus.RETIRED:
                        return True
                return False
            case DimensionReviewStatus.PUBLISHED:
                match next_:
                    case DimensionReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.limit) * self.margin, 2)

    def copy(self) -> DimensionReview:
        return DimensionReview(
            code=self.code,
            name=self.name,
            discount=self.discount,
            limit=self.limit,
            margin=self.margin,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_review(code: str, name: str) -> DimensionReview:
    """Starts a dimension review in status created."""
    return DimensionReview(
        code=code,
        name=name,
        discount=0.0,
        limit=0,
        margin=0.0,
        owner_id="",
        status=DimensionReviewStatus.CREATED,
    )


class DimensionReviewModifier(Protocol):
    """One step of the dimension review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionReview, value: float) -> float: ...


@dataclass
class CapDimensionReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameDimensionReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DimensionReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDimensionReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DimensionReviewEngine:
    """Runs the dimension review steps in order and keeps a trace of each."""

    steps: list[DimensionReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DimensionReview) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dimension_review_engine() -> DimensionReviewEngine:
    return DimensionReviewEngine(
        steps=[CapDimensionReviewAdjuster(cap=35038.0), NameDimensionReviewAdjuster(factors={"south": 1.38, "online": 1.36}), RoundingDimensionReviewAdjuster(step=0.05)],
        trace=[],
        floor=2.0,
        ceiling=33715.9,
    )


def dimension_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def dimension_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20156.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20156.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dimension_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
