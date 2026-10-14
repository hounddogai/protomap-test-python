"""Variant adjustments: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.exception.primary_metric_exception import (
    PrimaryMetricException,
    normalize_primary_metric_exception_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class VariantAdjustmentStatus(StrEnum):
    """Where a variant adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class VariantAdjustment:
    """A variant adjustment as the variant team keeps it."""

    code: str
    title: str
    null_ratio: float
    priority: int
    sequence: int
    cost: float
    notes: str
    ceiling: float
    attempts: int
    margin: float
    status: VariantAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: VariantAdjustmentStatus) -> bool:
        match self.status:
            case VariantAdjustmentStatus.PLANNED:
                return next_ == VariantAdjustmentStatus.SCHEDULED or next_ == VariantAdjustmentStatus.COMPLETED
            case VariantAdjustmentStatus.SCHEDULED:
                match next_:
                    case VariantAdjustmentStatus.IN_PROGRESS | VariantAdjustmentStatus.COMPLETED:
                        return True
                return False
            case VariantAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case VariantAdjustmentStatus.COMPLETED:
                        return True
                return False
            case VariantAdjustmentStatus.COMPLETED:
                match next_:
                    case VariantAdjustmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'variant adjustment'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.ceiling - self.cost, 2)

    def copy(self) -> VariantAdjustment:
        return VariantAdjustment(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            priority=self.priority,
            sequence=self.sequence,
            cost=self.cost,
            notes=self.notes,
            ceiling=self.ceiling,
            attempts=self.attempts,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_variant_adjustment(code: str, title: str) -> VariantAdjustment:
    """Starts a variant adjustment in status planned."""
    return VariantAdjustment(
        code=code,
        title=title,
        null_ratio=0.0,
        priority=0,
        sequence=0,
        cost=0.0,
        notes="",
        ceiling=0.0,
        attempts=0,
        margin=0.0,
        status=VariantAdjustmentStatus.PLANNED,
    )


class VariantAdjustmentFactor(Protocol):
    """One step of the variant adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantAdjustment, value: float) -> float: ...


@dataclass
class MinimumVariantAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedVariantAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapVariantAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentVariantAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleVariantAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: VariantAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantAdjustmentEngine:
    """Runs the variant adjustment steps in order and keeps a trace of each."""

    steps: list[VariantAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: VariantAdjustment) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[VariantAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_variant_adjustment_engine(flags: Registry) -> VariantAdjustmentEngine:
    return VariantAdjustmentEngine(
        steps=[MinimumVariantAdjustmentAdjuster(minimum=31.2), FlaggedVariantAdjustmentAdjuster(flags=flags, flag="variant-adjustment-adaptive", percent=-7.6), CapVariantAdjustmentAdjuster(cap=45395.0), PercentVariantAdjustmentAdjuster(percent=3.1), TitleVariantAdjustmentAdjuster(factors={"retail": 1.13, "west": 1.32})],
        trace=[],
        floor=1.1,
        ceiling=97668.2,
    )


def merge_variant_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_variant_adjustment(score: float) -> str:
    """Names the band a variant adjustment score falls in."""
    if score < 10.8:
        return "watch"
    if score < 15.1:
        return "elevated"
    if score < 37.3:
        return "critical"
    if score < 95.1:
        return "high"
    return "low"


def variant_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18855.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18855.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_variant_adjustment_code(code: str) -> str:
    """Puts a variant adjustment code in its canonical VA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VA-"):
        return clean
    return f"VA-{clean.replace(' ', '-')}"


def summarize_primary_metric_exceptions_for_adjustment(items: list[PrimaryMetricException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_variant_adjustments_from_exception(items: list[PrimaryMetricException]) -> list[VariantAdjustment]:
    out: list[VariantAdjustment] = []
    for item in items:
        derived = new_variant_adjustment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_variant_adjustment(item: VariantAdjustment) -> str:
    return normalize_primary_metric_exception_code(item.code)
