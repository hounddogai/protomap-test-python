"""Fallback variant exceptions: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackVariantExceptionStatus(StrEnum):
    """Where a fallback variant exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackVariantException:
    """A fallback variant exception. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    segment: str
    currency: str
    status: FallbackVariantExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackVariantExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackVariantExceptionStatus) -> bool:
        match self.status:
            case FallbackVariantExceptionStatus.PLANNED:
                return next_ == FallbackVariantExceptionStatus.SCHEDULED
            case FallbackVariantExceptionStatus.SCHEDULED:
                match next_:
                    case FallbackVariantExceptionStatus.IN_PROGRESS | FallbackVariantExceptionStatus.COMPLETED:
                        return True
                return False
            case FallbackVariantExceptionStatus.IN_PROGRESS:
                match next_:
                    case FallbackVariantExceptionStatus.COMPLETED | FallbackVariantExceptionStatus.CANCELLED:
                        return True
                return False
            case FallbackVariantExceptionStatus.COMPLETED:
                return next_ == FallbackVariantExceptionStatus.CANCELLED
        return False

    def move_to(self, next_: FallbackVariantExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback variant exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback variant exception'} {self.code}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> FallbackVariantException:
        return FallbackVariantException(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            segment=self.segment,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_variant_exception(code: str, title: str) -> FallbackVariantException:
    """Starts a fallback variant exception in status planned."""
    return FallbackVariantException(
        code=code,
        title=title,
        ends_at=0,
        segment="",
        currency="",
        status=FallbackVariantExceptionStatus.PLANNED,
    )


class FallbackVariantExceptionModifier(Protocol):
    """One step of the fallback variant exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackVariantException, value: float) -> float: ...


@dataclass
class MinimumFallbackVariantExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackVariantException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackVariantExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackVariantException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SegmentFallbackVariantExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: FallbackVariantException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingFallbackVariantExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackVariantException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackVariantExceptionEngine:
    """Runs the fallback variant exception steps in order and keeps a trace of each."""

    steps: list[FallbackVariantExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackVariantException) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[FallbackVariantException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_variant_exception_engine() -> FallbackVariantExceptionEngine:
    return FallbackVariantExceptionEngine(
        steps=[MinimumFallbackVariantExceptionAdjuster(minimum=20.9), TieredFallbackVariantExceptionAdjuster(bounds=[1624.0, 4310.0, 5722.0, 6808.0], rates=[0.87, 0.85, 0.93, 0.88]), SegmentFallbackVariantExceptionAdjuster(factors={"central": 0.84, "retail": 1.37, "north": 1.25}), RoundingFallbackVariantExceptionAdjuster(step=5.0)],
        trace=[],
        floor=3.0,
        ceiling=84590.2,
    )


@dataclass
class FallbackVariantExceptionView:
    """How screens and exports show a fallback variant exception."""

    code: str
    title_text: str
    ends_at: str
    segment: str
    currency: str
    status_label: str


def to_fallback_variant_exception_view(item: FallbackVariantException) -> FallbackVariantExceptionView:
    return FallbackVariantExceptionView(
        code=truncate(item.code, 64),
        title_text=item.title,
        ends_at=str(item.ends_at),
        segment=item.segment,
        currency=truncate(item.currency, 64),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_variant_exception_views(
    items: list[FallbackVariantException],
) -> list[FallbackVariantExceptionView]:
    views: list[FallbackVariantExceptionView] = []
    for item in items:
        views.append(to_fallback_variant_exception_view(item))
    return views


def sum_fallback_variant_exception_view(view: FallbackVariantExceptionView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


@dataclass
class FallbackVariantExceptionReport:
    """Totals of fallback variant exceptions by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_variant_exception_report(
    title: str,
    items: list[FallbackVariantException],
    clock: Clock,
) -> FallbackVariantExceptionReport:
    groups: dict[str, list[FallbackVariantException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackVariantException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return FallbackVariantExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_fallback_variant_exception(score: float) -> str:
    """Names the band a fallback variant exception score falls in."""
    if score < 13.9:
        return "elevated"
    if score < 20.4:
        return "ok"
    return "minimal"


def normalize_fallback_variant_exception_code(code: str) -> str:
    """Puts a fallback variant exception code in its canonical FVE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVE-"):
        return clean
    return f"FVE-{clean.replace(' ', '-')}"


def fallback_variant_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
