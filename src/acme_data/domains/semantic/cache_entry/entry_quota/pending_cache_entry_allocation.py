"""Pending cache entry allocations: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingCacheEntryAllocationStatus(StrEnum):
    """Where a pending cache entry allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingCacheEntryAllocation:
    """A pending cache entry allocation as the cache entry team keeps it."""

    code: str
    label: str
    unit: str
    ratio: float
    version: int
    tags: list[str]
    job_id: str
    status: PendingCacheEntryAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCacheEntryAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingCacheEntryAllocationStatus) -> bool:
        match self.status:
            case PendingCacheEntryAllocationStatus.REQUESTED:
                match next_:
                    case PendingCacheEntryAllocationStatus.REVOKED | PendingCacheEntryAllocationStatus.EXPIRED:
                        return True
                return False
            case PendingCacheEntryAllocationStatus.GRANTED:
                return next_ == PendingCacheEntryAllocationStatus.REVOKED or next_ == PendingCacheEntryAllocationStatus.EXPIRED
            case PendingCacheEntryAllocationStatus.REVOKED:
                match next_:
                    case PendingCacheEntryAllocationStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingCacheEntryAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cache entry allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.ratio * float(self.version), 2)

    def copy(self) -> PendingCacheEntryAllocation:
        return PendingCacheEntryAllocation(
            code=self.code,
            label=self.label,
            unit=self.unit,
            ratio=self.ratio,
            version=self.version,
            tags=self.tags,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_cache_entry_allocation(code: str, label: str) -> PendingCacheEntryAllocation:
    """Starts a pending cache entry allocation in status requested."""
    return PendingCacheEntryAllocation(
        code=code,
        label=label,
        unit="",
        ratio=0.0,
        version=0,
        tags=[],
        job_id="",
        status=PendingCacheEntryAllocationStatus.REQUESTED,
    )


class PendingCacheEntryAllocationStore(Protocol):
    """Keeps pending cache entry allocations by code."""

    def find(self, code: str) -> PendingCacheEntryAllocation | None: ...

    def save(self, item: PendingCacheEntryAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCacheEntryAllocation]: ...


@dataclass
class MemoryPendingCacheEntryAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCacheEntryAllocation]
    order: list[str]

    def find(self, code: str) -> PendingCacheEntryAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCacheEntryAllocation) -> None:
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

    def list(self) -> list[PendingCacheEntryAllocation]:
        out: list[PendingCacheEntryAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cache_entry_allocation_store() -> PendingCacheEntryAllocationStore:
    return MemoryPendingCacheEntryAllocationStore(items={}, order=[])


@dataclass
class CachedPendingCacheEntryAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCacheEntryAllocationStore
    entries: dict[str, PendingCacheEntryAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCacheEntryAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCacheEntryAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCacheEntryAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCacheEntryAllocation]:
        return self.inner.list()


def new_cached_pending_cache_entry_allocation_store(
    inner: MemoryPendingCacheEntryAllocationStore,
    ttl: int,
    clock: Clock,
) -> PendingCacheEntryAllocationStore:
    return CachedPendingCacheEntryAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCacheEntryAllocationQuery:
    """Selects pending cache entry allocations. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCacheEntryAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCacheEntryAllocation]) -> list[PendingCacheEntryAllocation]:
        matched: list[PendingCacheEntryAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cache_entry_allocations(
    store: PendingCacheEntryAllocationStore,
    query: PendingCacheEntryAllocationQuery,
) -> list[PendingCacheEntryAllocation]:
    return query.apply(store.list())


class PendingCacheEntryAllocationFactor(Protocol):
    """One step of the pending cache entry allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCacheEntryAllocation, value: float) -> float: ...


@dataclass
class TieredPendingCacheEntryAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCacheEntryAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingCacheEntryAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingCacheEntryAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingCacheEntryAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingCacheEntryAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingCacheEntryAllocationEngine:
    """Runs the pending cache entry allocation steps in order and keeps a trace of each."""

    steps: list[PendingCacheEntryAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingCacheEntryAllocation) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[PendingCacheEntryAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_cache_entry_allocation_engine() -> PendingCacheEntryAllocationEngine:
    return PendingCacheEntryAllocationEngine(
        steps=[TieredPendingCacheEntryAllocationAdjuster(bounds=[4024.0, 5250.0, 6950.0, 7046.0], rates=[0.82, 1.13, 0.96, 0.98]), PercentPendingCacheEntryAllocationAdjuster(percent=-24.0), MinimumPendingCacheEntryAllocationAdjuster(minimum=10.2)],
        trace=[],
        floor=4.8,
        ceiling=7946.7,
    )


def pending_cache_entry_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_pending_cache_entry_allocation_code(code: str) -> str:
    """Puts a pending cache entry allocation code in its canonical PCEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCEA-"):
        return clean
    return f"PCEA-{clean.replace(' ', '-')}"


def pending_cache_entry_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
