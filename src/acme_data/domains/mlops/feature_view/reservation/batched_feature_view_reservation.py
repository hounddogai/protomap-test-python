"""Batched feature view reservations: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class BatchedFeatureViewReservationStatus(StrEnum):
    """Where a batched feature view reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedFeatureViewReservation:
    """One batched feature view reservation, with what the planners need to act on it."""

    code: str
    title: str
    discount: float
    created_at: int
    timezone: str
    status: BatchedFeatureViewReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedFeatureViewReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedFeatureViewReservationStatus) -> bool:
        match self.status:
            case BatchedFeatureViewReservationStatus.DRAFT:
                return next_ == BatchedFeatureViewReservationStatus.CLOSED
            case BatchedFeatureViewReservationStatus.PENDING:
                return next_ == BatchedFeatureViewReservationStatus.ACTIVE or next_ == BatchedFeatureViewReservationStatus.SUSPENDED
            case BatchedFeatureViewReservationStatus.ACTIVE:
                match next_:
                    case BatchedFeatureViewReservationStatus.SUSPENDED | BatchedFeatureViewReservationStatus.CLOSED:
                        return True
                return False
            case BatchedFeatureViewReservationStatus.SUSPENDED:
                return next_ == BatchedFeatureViewReservationStatus.CLOSED
        return False

    def move_to(self, next_: BatchedFeatureViewReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched feature view reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(self.discount - float(self.created_at), 2)

    def copy(self) -> BatchedFeatureViewReservation:
        return BatchedFeatureViewReservation(
            code=self.code,
            title=self.title,
            discount=self.discount,
            created_at=self.created_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_feature_view_reservation(code: str, title: str) -> BatchedFeatureViewReservation:
    """Starts a batched feature view reservation in status draft."""
    return BatchedFeatureViewReservation(
        code=code,
        title=title,
        discount=0.0,
        created_at=0,
        timezone="",
        status=BatchedFeatureViewReservationStatus.DRAFT,
    )


class BatchedFeatureViewReservationRule(Protocol):
    """A rule a batched feature view reservation must pass. Check returns its problems, or none."""

    def check(self, item: BatchedFeatureViewReservation) -> list[str]: ...


@dataclass
class BatchedFeatureViewReservationCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedFeatureViewReservation) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedFeatureViewReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedFeatureViewReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class BatchedFeatureViewReservationTitleLengthRule:
    max_length: int

    def check(self, item: BatchedFeatureViewReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedFeatureViewReservationRequiredTimezoneRule:
    message: str

    def check(self, item: BatchedFeatureViewReservation) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedFeatureViewReservationRequiredTitleRule:
    message: str

    def check(self, item: BatchedFeatureViewReservation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedFeatureViewReservationValidator:
    """Runs every rule of a batched feature view reservation."""

    rules: list[BatchedFeatureViewReservationRule]

    def validate(self, item: BatchedFeatureViewReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedFeatureViewReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedFeatureViewReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_feature_view_reservation_validator() -> BatchedFeatureViewReservationValidator:
    return BatchedFeatureViewReservationValidator(
        rules=[BatchedFeatureViewReservationCreatedAtRangeRule(min=64, max=86400), BatchedFeatureViewReservationAllowedCodeRule(allowed=[]), BatchedFeatureViewReservationTitleLengthRule(max_length=64), BatchedFeatureViewReservationRequiredTimezoneRule(message="batched feature view reservation needs this field"), BatchedFeatureViewReservationRequiredTitleRule(message="batched feature view reservation needs this field")],
    )


class BatchedFeatureViewReservationAdjuster(Protocol):
    """One step of the batched feature view reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedFeatureViewReservation, value: float) -> float: ...


@dataclass
class TitleBatchedFeatureViewReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedFeatureViewReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedFeatureViewReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedFeatureViewReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedFeatureViewReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedFeatureViewReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedFeatureViewReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedFeatureViewReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedFeatureViewReservationDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: BatchedFeatureViewReservation, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class FlaggedBatchedFeatureViewReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedFeatureViewReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedFeatureViewReservationEngine:
    """Runs the batched feature view reservation steps in order and keeps a trace of each."""

    steps: list[BatchedFeatureViewReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedFeatureViewReservation) -> float:
        current = item.effective_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedFeatureViewReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_feature_view_reservation_engine(flags: Registry) -> BatchedFeatureViewReservationEngine:
    return BatchedFeatureViewReservationEngine(
        steps=[TitleBatchedFeatureViewReservationAdjuster(factors={"retail": 1.22, "online": 1.15, "east": 1.04}), CapBatchedFeatureViewReservationAdjuster(cap=10166.0), TieredBatchedFeatureViewReservationAdjuster(bounds=[7962.0, 9679.0], rates=[1.06, 1.05]), MinimumBatchedFeatureViewReservationAdjuster(minimum=48.0), BatchedFeatureViewReservationDiscountOffsetAdjuster(weight=0.21), FlaggedBatchedFeatureViewReservationAdjuster(flags=flags, flag="batched-feature-view-reservation-manual", percent=-1.3)],
        trace=[],
        floor=0.7,
        ceiling=28944.1,
    )


@dataclass
class BatchedFeatureViewReservationView:
    """How screens and exports show a batched feature view reservation."""

    code_text: str
    title: str
    discount: str
    created_at: str
    timezone: str
    status_label: str


def to_batched_feature_view_reservation_view(
    item: BatchedFeatureViewReservation,
) -> BatchedFeatureViewReservationView:
    return BatchedFeatureViewReservationView(
        code_text=item.code,
        title=item.title,
        discount=format(item.discount, ".2f"),
        created_at=str(item.created_at),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_batched_feature_view_reservation_views(
    items: list[BatchedFeatureViewReservation],
) -> list[BatchedFeatureViewReservationView]:
    views: list[BatchedFeatureViewReservationView] = []
    for item in items:
        views.append(to_batched_feature_view_reservation_view(item))
    return views


def sum_batched_feature_view_reservation_view(view: BatchedFeatureViewReservationView) -> float:
    parsed_discount = float(view.discount)
    parsed_created_at = int(view.created_at)
    return parsed_discount + float(parsed_created_at)


def batched_feature_view_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_feature_view_reservation(score: float) -> str:
    """Names the band a batched feature view reservation score falls in."""
    if score < 24.1:
        return "low"
    if score < 54.1:
        return "critical"
    return "high"
