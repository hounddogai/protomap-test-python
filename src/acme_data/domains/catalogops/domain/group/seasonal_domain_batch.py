"""Seasonal domain batches: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.snapshot.pending_classification_group import (
    PendingClassificationGroup,
)
from acme_data.domains.catalogops.classification.snapshot.primary_classification_threshold import (
    primary_classification_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalDomainBatchStatus(StrEnum):
    """Where a seasonal domain batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalDomainBatch:
    """The record of a seasonal domain batch and its current status."""

    code: str
    name: str
    grace_days: int
    currency: str
    threshold: float
    batch_size: int
    segment: str
    description: str
    attempts: int
    floor_value: float
    contact_email: str
    status: SeasonalDomainBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDomainBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDomainBatchStatus) -> bool:
        match self.status:
            case SeasonalDomainBatchStatus.DRAFT:
                return next_ == SeasonalDomainBatchStatus.PENDING or next_ == SeasonalDomainBatchStatus.CLOSED
            case SeasonalDomainBatchStatus.PENDING:
                return next_ == SeasonalDomainBatchStatus.SUSPENDED
            case SeasonalDomainBatchStatus.ACTIVE:
                return next_ == SeasonalDomainBatchStatus.SUSPENDED
            case SeasonalDomainBatchStatus.SUSPENDED:
                match next_:
                    case SeasonalDomainBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDomainBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal domain batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.batch_size) * float(self.attempts), 2)

    def copy(self) -> SeasonalDomainBatch:
        return SeasonalDomainBatch(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            currency=self.currency,
            threshold=self.threshold,
            batch_size=self.batch_size,
            segment=self.segment,
            description=self.description,
            attempts=self.attempts,
            floor_value=self.floor_value,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_domain_batch(code: str, name: str) -> SeasonalDomainBatch:
    """Starts a seasonal domain batch in status draft."""
    return SeasonalDomainBatch(
        code=code,
        name=name,
        grace_days=0,
        currency="",
        threshold=0.0,
        batch_size=0,
        segment="",
        description="",
        attempts=0,
        floor_value=0.0,
        contact_email="",
        status=SeasonalDomainBatchStatus.DRAFT,
    )


class SeasonalDomainBatchRule(Protocol):
    """A rule a seasonal domain batch must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDomainBatch) -> list[str]: ...


@dataclass
class SeasonalDomainBatchBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDomainBatch) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDomainBatchSegmentLengthRule:
    max_length: int

    def check(self, item: SeasonalDomainBatch) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDomainBatchCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalDomainBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalDomainBatchValidator:
    """Runs every rule of a seasonal domain batch."""

    rules: list[SeasonalDomainBatchRule]

    def validate(self, item: SeasonalDomainBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalDomainBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDomainBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_domain_batch_validator() -> SeasonalDomainBatchValidator:
    return SeasonalDomainBatchValidator(
        rules=[SeasonalDomainBatchBatchSizeRangeRule(min=64, max=1000), SeasonalDomainBatchSegmentLengthRule(max_length=120), SeasonalDomainBatchCodeLengthRule(max_length=16)],
    )


class SeasonalDomainBatchAdjuster(Protocol):
    """One step of the seasonal domain batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDomainBatch, value: float) -> float: ...


@dataclass
class SeasonalDomainBatchBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: SeasonalDomainBatch, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class CapSeasonalDomainBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalDomainBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSeasonalDomainBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalDomainBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalDomainBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalDomainBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalDomainBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalDomainBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalDomainBatchEngine:
    """Runs the seasonal domain batch steps in order and keeps a trace of each."""

    steps: list[SeasonalDomainBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalDomainBatch) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalDomainBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_domain_batch_engine() -> SeasonalDomainBatchEngine:
    return SeasonalDomainBatchEngine(
        steps=[SeasonalDomainBatchBatchSizeOffsetAdjuster(weight=1.2), CapSeasonalDomainBatchAdjuster(cap=8527.0), MinimumSeasonalDomainBatchAdjuster(minimum=42.5), TieredSeasonalDomainBatchAdjuster(bounds=[3532.0, 6192.0], rates=[0.8, 1.18]), PercentSeasonalDomainBatchAdjuster(percent=-2.5)],
        trace=[],
        floor=3.8,
        ceiling=3005.9,
    )


@dataclass
class SeasonalDomainBatchReport:
    """Totals of seasonal domain batches by segment."""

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


def build_seasonal_domain_batch_report(
    title: str,
    items: list[SeasonalDomainBatch],
    clock: Clock,
) -> SeasonalDomainBatchReport:
    groups: dict[str, list[SeasonalDomainBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalDomainBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return SeasonalDomainBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_domain_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_seasonal_domain_batch(score: float) -> str:
    """Names the band a seasonal domain batch score falls in."""
    if score < 8.7:
        return "high"
    if score < 45.6:
        return "watch"
    return "ok"


def summarize_pending_classification_groups_for_batch(items: list[PendingClassificationGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_seasonal_domain_batches_from_group(items: list[PendingClassificationGroup]) -> list[SeasonalDomainBatch]:
    out: list[SeasonalDomainBatch] = []
    for item in items:
        derived = new_seasonal_domain_batch(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_seasonal_domain_batch(item: SeasonalDomainBatch) -> float:
    return primary_classification_threshold_weight(5, True)
