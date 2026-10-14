"""Batched dimension preferences: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class BatchedDimensionPreferenceStatus(StrEnum):
    """Where a batched dimension preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedDimensionPreference:
    """The record of a batched dimension preference and its current status."""

    code: str
    title: str
    quantity: int
    column: str
    row_count: int
    margin: float
    weight: float
    approved: bool
    checksum: str
    category: str
    source: str
    status: BatchedDimensionPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDimensionPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedDimensionPreferenceStatus) -> bool:
        match self.status:
            case BatchedDimensionPreferenceStatus.IDLE:
                return next_ == BatchedDimensionPreferenceStatus.READY or next_ == BatchedDimensionPreferenceStatus.DRAINING
            case BatchedDimensionPreferenceStatus.WARMING:
                match next_:
                    case BatchedDimensionPreferenceStatus.READY | BatchedDimensionPreferenceStatus.STOPPED:
                        return True
                return False
            case BatchedDimensionPreferenceStatus.READY:
                match next_:
                    case BatchedDimensionPreferenceStatus.DRAINING | BatchedDimensionPreferenceStatus.STOPPED:
                        return True
                return False
            case BatchedDimensionPreferenceStatus.DRAINING:
                match next_:
                    case BatchedDimensionPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedDimensionPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched dimension preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.row_count) + self.weight, 2)

    def copy(self) -> BatchedDimensionPreference:
        return BatchedDimensionPreference(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            column=self.column,
            row_count=self.row_count,
            margin=self.margin,
            weight=self.weight,
            approved=self.approved,
            checksum=self.checksum,
            category=self.category,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_dimension_preference(code: str, title: str) -> BatchedDimensionPreference:
    """Starts a batched dimension preference in status idle."""
    return BatchedDimensionPreference(
        code=code,
        title=title,
        quantity=0,
        column="",
        row_count=0,
        margin=0.0,
        weight=0.0,
        approved=False,
        checksum="",
        category="",
        source="",
        status=BatchedDimensionPreferenceStatus.IDLE,
    )


class BatchedDimensionPreferenceStore(Protocol):
    """Keeps batched dimension preferences by code."""

    def find(self, code: str) -> BatchedDimensionPreference | None: ...

    def save(self, item: BatchedDimensionPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDimensionPreference]: ...


@dataclass
class MemoryBatchedDimensionPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDimensionPreference]
    order: list[str]

    def find(self, code: str) -> BatchedDimensionPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDimensionPreference) -> None:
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

    def list(self) -> list[BatchedDimensionPreference]:
        out: list[BatchedDimensionPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_dimension_preference_store() -> BatchedDimensionPreferenceStore:
    return MemoryBatchedDimensionPreferenceStore(items={}, order=[])


@dataclass
class CachedBatchedDimensionPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDimensionPreferenceStore
    entries: dict[str, BatchedDimensionPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDimensionPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDimensionPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDimensionPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDimensionPreference]:
        return self.inner.list()


def new_cached_batched_dimension_preference_store(
    inner: MemoryBatchedDimensionPreferenceStore,
    ttl: int,
    clock: Clock,
) -> BatchedDimensionPreferenceStore:
    return CachedBatchedDimensionPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDimensionPreferenceQuery:
    """Selects batched dimension preferences. Empty fields match all."""

    category: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDimensionPreference) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDimensionPreference]) -> list[BatchedDimensionPreference]:
        matched: list[BatchedDimensionPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_dimension_preferences(
    store: BatchedDimensionPreferenceStore,
    query: BatchedDimensionPreferenceQuery,
) -> list[BatchedDimensionPreference]:
    return query.apply(store.list())


class BatchedDimensionPreferenceModifier(Protocol):
    """One step of the batched dimension preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDimensionPreference, value: float) -> float: ...


@dataclass
class TieredBatchedDimensionPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDimensionPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedDimensionPreferenceWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: BatchedDimensionPreference, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentBatchedDimensionPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedDimensionPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryBatchedDimensionPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: BatchedDimensionPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedDimensionPreferenceEngine:
    """Runs the batched dimension preference steps in order and keeps a trace of each."""

    steps: list[BatchedDimensionPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedDimensionPreference) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedDimensionPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_dimension_preference_engine() -> BatchedDimensionPreferenceEngine:
    return BatchedDimensionPreferenceEngine(
        steps=[TieredBatchedDimensionPreferenceAdjuster(bounds=[2260.0, 5560.0, 7957.0, 9147.0], rates=[0.92, 1.1, 1.08, 1.17]), BatchedDimensionPreferenceWeightOffsetAdjuster(weight=0.85), PercentBatchedDimensionPreferenceAdjuster(percent=15.5), CategoryBatchedDimensionPreferenceAdjuster(factors={"west": 1.06, "north": 0.96})],
        trace=[],
        floor=2.1,
        ceiling=23262.9,
    )


@dataclass
class BatchedDimensionPreferenceView:
    """How screens and exports show a batched dimension preference."""

    code_text: str
    title: str
    quantity: str
    column: str
    row_count: str
    margin: str
    weight: str
    approved: str
    checksum: str
    category: str
    source: str
    status_label: str


def to_batched_dimension_preference_view(item: BatchedDimensionPreference) -> BatchedDimensionPreferenceView:
    return BatchedDimensionPreferenceView(
        code_text=item.code,
        title=item.title,
        quantity=str(item.quantity),
        column=item.column,
        row_count=str(item.row_count),
        margin=format(item.margin, ".2f"),
        weight=format(item.weight, ".2f"),
        approved=f"{item.approved}",
        checksum=truncate(item.checksum, 40),
        category=item.category,
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_batched_dimension_preference_views(
    items: list[BatchedDimensionPreference],
) -> list[BatchedDimensionPreferenceView]:
    views: list[BatchedDimensionPreferenceView] = []
    for item in items:
        views.append(to_batched_dimension_preference_view(item))
    return views


def sum_batched_dimension_preference_view(view: BatchedDimensionPreferenceView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_row_count = int(view.row_count)
    parsed_margin = float(view.margin)
    return float(parsed_quantity) + float(parsed_row_count) + parsed_margin


def batched_dimension_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_dimension_preference(score: float) -> str:
    """Names the band a batched dimension preference score falls in."""
    if score < 13.0:
        return "ok"
    if score < 87.1:
        return "high"
    if score < 94.0:
        return "medium"
    return "low"


def merge_batched_dimension_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
