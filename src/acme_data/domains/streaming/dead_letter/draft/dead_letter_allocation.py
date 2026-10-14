"""Dead letter allocations: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_entry import consumer_lag_entry_weight
from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_request import ConsumerLagRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterAllocationStatus(StrEnum):
    """Where a dead letter allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterAllocation:
    """The record of a dead letter allocation and its current status."""

    code: str
    name: str
    window_days: int
    row_count: int
    floor_value: float
    sequence: int
    ratio: float
    priority: int
    capacity: int
    notes: str
    watermark: int
    status: DeadLetterAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterAllocationStatus) -> bool:
        match self.status:
            case DeadLetterAllocationStatus.PLANNED:
                match next_:
                    case DeadLetterAllocationStatus.CANCELLED:
                        return True
                return False
            case DeadLetterAllocationStatus.SCHEDULED:
                return next_ == DeadLetterAllocationStatus.IN_PROGRESS or next_ == DeadLetterAllocationStatus.CANCELLED
            case DeadLetterAllocationStatus.IN_PROGRESS:
                match next_:
                    case DeadLetterAllocationStatus.COMPLETED:
                        return True
                return False
            case DeadLetterAllocationStatus.COMPLETED:
                match next_:
                    case DeadLetterAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_load(self) -> float:
        return round(float(self.row_count) * float(self.sequence), 2)

    def copy(self) -> DeadLetterAllocation:
        return DeadLetterAllocation(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            row_count=self.row_count,
            floor_value=self.floor_value,
            sequence=self.sequence,
            ratio=self.ratio,
            priority=self.priority,
            capacity=self.capacity,
            notes=self.notes,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_allocation(code: str, name: str) -> DeadLetterAllocation:
    """Starts a dead letter allocation in status planned."""
    return DeadLetterAllocation(
        code=code,
        name=name,
        window_days=0,
        row_count=0,
        floor_value=0.0,
        sequence=0,
        ratio=0.0,
        priority=0,
        capacity=0,
        notes="",
        watermark=0,
        status=DeadLetterAllocationStatus.PLANNED,
    )


class DeadLetterAllocationStore(Protocol):
    """Keeps dead letter allocations by code."""

    def find(self, code: str) -> DeadLetterAllocation | None: ...

    def save(self, item: DeadLetterAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterAllocation]: ...


@dataclass
class MemoryDeadLetterAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterAllocation]
    order: list[str]

    def find(self, code: str) -> DeadLetterAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterAllocation) -> None:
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

    def list(self) -> list[DeadLetterAllocation]:
        out: list[DeadLetterAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_allocation_store() -> DeadLetterAllocationStore:
    return MemoryDeadLetterAllocationStore(items={}, order=[])


@dataclass
class CachedDeadLetterAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterAllocationStore
    entries: dict[str, DeadLetterAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterAllocation]:
        return self.inner.list()


def new_cached_dead_letter_allocation_store(
    inner: MemoryDeadLetterAllocationStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterAllocationStore:
    return CachedDeadLetterAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterAllocationQuery:
    """Selects dead letter allocations. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterAllocation]) -> list[DeadLetterAllocation]:
        matched: list[DeadLetterAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_allocations(
    store: DeadLetterAllocationStore,
    query: DeadLetterAllocationQuery,
) -> list[DeadLetterAllocation]:
    return query.apply(store.list())


class DeadLetterAllocationAdjuster(Protocol):
    """One step of the dead letter allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterAllocation, value: float) -> float: ...


@dataclass
class DeadLetterAllocationSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: DeadLetterAllocation, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class PercentDeadLetterAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDeadLetterAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDeadLetterAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDeadLetterAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeadLetterAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDeadLetterAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeadLetterAllocationEngine:
    """Runs the dead letter allocation steps in order and keeps a trace of each."""

    steps: list[DeadLetterAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeadLetterAllocation) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dead_letter_allocation_engine(flags: Registry) -> DeadLetterAllocationEngine:
    return DeadLetterAllocationEngine(
        steps=[DeadLetterAllocationSequenceOffsetAdjuster(weight=0.99), PercentDeadLetterAllocationAdjuster(percent=8.5), MinimumDeadLetterAllocationAdjuster(minimum=0.5), FlaggedDeadLetterAllocationAdjuster(flags=flags, flag="dead-letter-allocation-strict", percent=-0.7), NameDeadLetterAllocationAdjuster(factors={"east": 0.8, "retail": 1.21, "north": 1.02}), TieredDeadLetterAllocationAdjuster(bounds=[2268.0, 2290.0, 2598.0, 6321.0], rates=[1.03, 1.09, 0.9, 0.89])],
        trace=[],
        floor=0.3,
        ceiling=61978.9,
    )


@dataclass
class DeadLetterAllocationReport:
    """Totals of dead letter allocations by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_dead_letter_allocation_report(
    title: str,
    items: list[DeadLetterAllocation],
    clock: Clock,
) -> DeadLetterAllocationReport:
    groups: dict[str, list[DeadLetterAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return DeadLetterAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dead_letter_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_dead_letter_allocation_code(code: str) -> str:
    """Puts a dead letter allocation code in its canonical DLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLA-"):
        return clean
    return f"DLA-{clean.replace(' ', '-')}"


def summarize_consumer_lag_requests_for_allocation(items: list[ConsumerLagRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_dead_letter_allocations_from_request(items: list[ConsumerLagRequest]) -> list[DeadLetterAllocation]:
    out: list[DeadLetterAllocation] = []
    for item in items:
        derived = new_dead_letter_allocation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_dead_letter_allocation(item: DeadLetterAllocation) -> float:
    return consumer_lag_entry_weight(9, True)
