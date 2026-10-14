"""Primary topic allocations: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryTopicAllocationStatus(StrEnum):
    """Where a primary topic allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryTopicAllocation:
    """The record of a primary topic allocation and its current status."""

    code: str
    title: str
    name: str
    notes: str
    attributes: dict[str, str]
    column: str
    attempts: int
    status: PrimaryTopicAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTopicAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryTopicAllocationStatus) -> bool:
        match self.status:
            case PrimaryTopicAllocationStatus.NEW:
                match next_:
                    case PrimaryTopicAllocationStatus.QUEUED | PrimaryTopicAllocationStatus.DONE:
                        return True
                return False
            case PrimaryTopicAllocationStatus.QUEUED:
                return next_ == PrimaryTopicAllocationStatus.DONE or next_ == PrimaryTopicAllocationStatus.FAILED
            case PrimaryTopicAllocationStatus.RUNNING:
                return next_ == PrimaryTopicAllocationStatus.DONE
            case PrimaryTopicAllocationStatus.DONE:
                return next_ == PrimaryTopicAllocationStatus.FAILED
        return False

    def move_to(self, next_: PrimaryTopicAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary topic allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary topic allocation'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> PrimaryTopicAllocation:
        return PrimaryTopicAllocation(
            code=self.code,
            title=self.title,
            name=self.name,
            notes=self.notes,
            attributes=self.attributes,
            column=self.column,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_topic_allocation(code: str, title: str) -> PrimaryTopicAllocation:
    """Starts a primary topic allocation in status new."""
    return PrimaryTopicAllocation(
        code=code,
        title=title,
        name="",
        notes="",
        attributes={},
        column="",
        attempts=0,
        status=PrimaryTopicAllocationStatus.NEW,
    )


class PrimaryTopicAllocationStore(Protocol):
    """Keeps primary topic allocations by code."""

    def find(self, code: str) -> PrimaryTopicAllocation | None: ...

    def save(self, item: PrimaryTopicAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTopicAllocation]: ...


@dataclass
class MemoryPrimaryTopicAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTopicAllocation]
    order: list[str]

    def find(self, code: str) -> PrimaryTopicAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTopicAllocation) -> None:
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

    def list(self) -> list[PrimaryTopicAllocation]:
        out: list[PrimaryTopicAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_topic_allocation_store() -> PrimaryTopicAllocationStore:
    return MemoryPrimaryTopicAllocationStore(items={}, order=[])


@dataclass
class CachedPrimaryTopicAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTopicAllocationStore
    entries: dict[str, PrimaryTopicAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTopicAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTopicAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTopicAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTopicAllocation]:
        return self.inner.list()


def new_cached_primary_topic_allocation_store(
    inner: MemoryPrimaryTopicAllocationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTopicAllocationStore:
    return CachedPrimaryTopicAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTopicAllocationQuery:
    """Selects primary topic allocations. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTopicAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTopicAllocation]) -> list[PrimaryTopicAllocation]:
        matched: list[PrimaryTopicAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_topic_allocations(
    store: PrimaryTopicAllocationStore,
    query: PrimaryTopicAllocationQuery,
) -> list[PrimaryTopicAllocation]:
    return query.apply(store.list())


class PrimaryTopicAllocationFactor(Protocol):
    """One step of the primary topic allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryTopicAllocation, value: float) -> float: ...


@dataclass
class PercentPrimaryTopicAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryTopicAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryTopicAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryTopicAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimaryTopicAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryTopicAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryTopicAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryTopicAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryTopicAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryTopicAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryTopicAllocationAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: PrimaryTopicAllocation, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class PrimaryTopicAllocationEngine:
    """Runs the primary topic allocation steps in order and keeps a trace of each."""

    steps: list[PrimaryTopicAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryTopicAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryTopicAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_topic_allocation_engine() -> PrimaryTopicAllocationEngine:
    return PrimaryTopicAllocationEngine(
        steps=[PercentPrimaryTopicAllocationAdjuster(percent=-13.3), RoundingPrimaryTopicAllocationAdjuster(step=0.05), CapPrimaryTopicAllocationAdjuster(cap=41048.0), MinimumPrimaryTopicAllocationAdjuster(minimum=44.7), TieredPrimaryTopicAllocationAdjuster(bounds=[1893.0, 9346.0], rates=[1.06, 0.9]), PrimaryTopicAllocationAttemptsOffsetAdjuster(weight=1.6)],
        trace=[],
        floor=0.3,
        ceiling=84831.4,
    )


@dataclass
class PrimaryTopicAllocationReport:
    """Totals of primary topic allocations by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_topic_allocation_report(
    title: str,
    items: list[PrimaryTopicAllocation],
    clock: Clock,
) -> PrimaryTopicAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryTopicAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_topic_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def primary_topic_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83308.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83308.0:
            break
        spent += amount
        accepted += 1
    return accepted
