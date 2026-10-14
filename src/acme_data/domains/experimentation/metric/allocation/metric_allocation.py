"""Metric allocations: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.reservation.capped_exposure_reservation import (
    CappedExposureReservation,
)
from acme_data.domains.experimentation.exposure.reservation.exposure_reservation import exposure_reservation_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MetricAllocationStatus(StrEnum):
    """Where a metric allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MetricAllocation:
    """The record of a metric allocation and its current status."""

    code: str
    title: str
    pinned: bool
    freshness_hours: int
    amount: float
    capacity: int
    watermark: int
    category: str
    notes: str
    floor_value: float
    region: str
    status: MetricAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MetricAllocationStatus) -> bool:
        match self.status:
            case MetricAllocationStatus.OPEN:
                match next_:
                    case MetricAllocationStatus.IN_REVIEW | MetricAllocationStatus.RESOLVED:
                        return True
                return False
            case MetricAllocationStatus.IN_REVIEW:
                return next_ == MetricAllocationStatus.REOPENED or next_ == MetricAllocationStatus.ARCHIVED
            case MetricAllocationStatus.RESOLVED:
                match next_:
                    case MetricAllocationStatus.REOPENED | MetricAllocationStatus.ARCHIVED:
                        return True
                return False
            case MetricAllocationStatus.REOPENED:
                return next_ == MetricAllocationStatus.ARCHIVED
        return False

    def move_to(self, next_: MetricAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(float(self.capacity) + float(self.watermark), 2)

    def copy(self) -> MetricAllocation:
        return MetricAllocation(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            capacity=self.capacity,
            watermark=self.watermark,
            category=self.category,
            notes=self.notes,
            floor_value=self.floor_value,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_metric_allocation(code: str, title: str) -> MetricAllocation:
    """Starts a metric allocation in status open."""
    return MetricAllocation(
        code=code,
        title=title,
        pinned=False,
        freshness_hours=0,
        amount=0.0,
        capacity=0,
        watermark=0,
        category="",
        notes="",
        floor_value=0.0,
        region="",
        status=MetricAllocationStatus.OPEN,
    )


class MetricAllocationStore(Protocol):
    """Keeps metric allocations by code."""

    def find(self, code: str) -> MetricAllocation | None: ...

    def save(self, item: MetricAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricAllocation]: ...


@dataclass
class MemoryMetricAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricAllocation]
    order: list[str]

    def find(self, code: str) -> MetricAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricAllocation) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[MetricAllocation]:
        out: list[MetricAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_allocation_store() -> MetricAllocationStore:
    return MemoryMetricAllocationStore(items={}, order=[])


@dataclass
class CachedMetricAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricAllocationStore
    entries: dict[str, MetricAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricAllocation]:
        return self.inner.list()


def new_cached_metric_allocation_store(
    inner: MemoryMetricAllocationStore,
    ttl: int,
    clock: Clock,
) -> MetricAllocationStore:
    return CachedMetricAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricAllocationQuery:
    """Selects metric allocations. Empty fields match all."""

    category: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricAllocation]) -> list[MetricAllocation]:
        matched: list[MetricAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_allocations(store: MetricAllocationStore, query: MetricAllocationQuery) -> list[MetricAllocation]:
    return query.apply(store.list())


class MetricAllocationFactor(Protocol):
    """One step of the metric allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MetricAllocation, value: float) -> float: ...


@dataclass
class TieredMetricAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MetricAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryMetricAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: MetricAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMetricAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MetricAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MetricAllocationEngine:
    """Runs the metric allocation steps in order and keeps a trace of each."""

    steps: list[MetricAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MetricAllocation) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[MetricAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_metric_allocation_engine() -> MetricAllocationEngine:
    return MetricAllocationEngine(
        steps=[TieredMetricAllocationAdjuster(bounds=[3283.0, 3320.0, 6769.0, 8718.0], rates=[1.0, 1.15, 0.82, 0.85]), CategoryMetricAllocationAdjuster(factors={"east": 1.38}), MinimumMetricAllocationAdjuster(minimum=35.3)],
        trace=[],
        floor=4.3,
        ceiling=79634.5,
    )


@dataclass
class MetricAllocationReport:
    """Totals of metric allocations by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_metric_allocation_report(
    title: str,
    items: list[MetricAllocation],
    clock: Clock,
) -> MetricAllocationReport:
    groups: dict[str, list[MetricAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MetricAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return MetricAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def metric_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_metric_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_metric_allocation_code(code: str) -> str:
    """Puts a metric allocation code in its canonical MA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MA-"):
        return clean
    return f"MA-{clean.replace(' ', '-')}"


def metric_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_exposure_reservations_for_allocation(
    items: list[CappedExposureReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_metric_allocations_from_reservation(items: list[CappedExposureReservation]) -> list[MetricAllocation]:
    out: list[MetricAllocation] = []
    for item in items:
        derived = new_metric_allocation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_metric_allocation(item: MetricAllocation) -> float:
    return exposure_reservation_weight(5, True)
