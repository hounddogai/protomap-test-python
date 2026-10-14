"""Cache entry snapshots: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CacheEntrySnapshotStatus(StrEnum):
    """Where a cache entry snapshot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntrySnapshot:
    """A cache entry snapshot. Its code is unique within a tenant."""

    code: str
    name: str
    capacity: int
    budget: float
    rate: float
    ratio: float
    cost: float
    window_days: int
    status: CacheEntrySnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntrySnapshotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntrySnapshotStatus) -> bool:
        match self.status:
            case CacheEntrySnapshotStatus.CREATED:
                return next_ == CacheEntrySnapshotStatus.PUBLISHED or next_ == CacheEntrySnapshotStatus.RETIRED
            case CacheEntrySnapshotStatus.VALIDATED:
                match next_:
                    case CacheEntrySnapshotStatus.PUBLISHED | CacheEntrySnapshotStatus.RETIRED:
                        return True
                return False
            case CacheEntrySnapshotStatus.PUBLISHED:
                match next_:
                    case CacheEntrySnapshotStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntrySnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(self.ratio - self.budget, 2)

    def copy(self) -> CacheEntrySnapshot:
        return CacheEntrySnapshot(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            budget=self.budget,
            rate=self.rate,
            ratio=self.ratio,
            cost=self.cost,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cache_entry_snapshot(code: str, name: str) -> CacheEntrySnapshot:
    """Starts a cache entry snapshot in status created."""
    return CacheEntrySnapshot(
        code=code,
        name=name,
        capacity=0,
        budget=0.0,
        rate=0.0,
        ratio=0.0,
        cost=0.0,
        window_days=0,
        status=CacheEntrySnapshotStatus.CREATED,
    )


class CacheEntrySnapshotStore(Protocol):
    """Keeps cache entry snapshots by code."""

    def find(self, code: str) -> CacheEntrySnapshot | None: ...

    def save(self, item: CacheEntrySnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntrySnapshot]: ...


@dataclass
class MemoryCacheEntrySnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntrySnapshot]
    order: list[str]

    def find(self, code: str) -> CacheEntrySnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntrySnapshot) -> None:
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

    def list(self) -> list[CacheEntrySnapshot]:
        out: list[CacheEntrySnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_snapshot_store() -> CacheEntrySnapshotStore:
    return MemoryCacheEntrySnapshotStore(items={}, order=[])


@dataclass
class CachedCacheEntrySnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntrySnapshotStore
    entries: dict[str, CacheEntrySnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntrySnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntrySnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntrySnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntrySnapshot]:
        return self.inner.list()


def new_cached_cache_entry_snapshot_store(
    inner: MemoryCacheEntrySnapshotStore,
    ttl: int,
    clock: Clock,
) -> CacheEntrySnapshotStore:
    return CachedCacheEntrySnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntrySnapshotQuery:
    """Selects cache entry snapshots. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntrySnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntrySnapshot]) -> list[CacheEntrySnapshot]:
        matched: list[CacheEntrySnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_snapshots(
    store: CacheEntrySnapshotStore,
    query: CacheEntrySnapshotQuery,
) -> list[CacheEntrySnapshot]:
    return query.apply(store.list())


class CacheEntrySnapshotFactor(Protocol):
    """One step of the cache entry snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntrySnapshot, value: float) -> float: ...


@dataclass
class FlaggedCacheEntrySnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntrySnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCacheEntrySnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntrySnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCacheEntrySnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntrySnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCacheEntrySnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntrySnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntrySnapshotCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: CacheEntrySnapshot, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class CacheEntrySnapshotEngine:
    """Runs the cache entry snapshot steps in order and keeps a trace of each."""

    steps: list[CacheEntrySnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntrySnapshot) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntrySnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_snapshot_engine(flags: Registry) -> CacheEntrySnapshotEngine:
    return CacheEntrySnapshotEngine(
        steps=[FlaggedCacheEntrySnapshotAdjuster(flags=flags, flag="cache-entry-snapshot-regional", percent=-4.5), MinimumCacheEntrySnapshotAdjuster(minimum=27.2), RoundingCacheEntrySnapshotAdjuster(step=0.05), CapCacheEntrySnapshotAdjuster(cap=28692.0), CacheEntrySnapshotCapacityOffsetAdjuster(weight=0.02)],
        trace=[],
        floor=1.1,
        ceiling=99877.1,
    )


@dataclass
class CacheEntrySnapshotView:
    """How screens and exports show a cache entry snapshot."""

    code: str
    name: str
    capacity: str
    budget_text: str
    rate_text: str
    ratio_text: str
    cost: str
    window_days: str
    status_label: str


def to_cache_entry_snapshot_view(item: CacheEntrySnapshot) -> CacheEntrySnapshotView:
    return CacheEntrySnapshotView(
        code=truncate(item.code, 80),
        name=item.name,
        capacity=str(item.capacity),
        budget_text=format(item.budget, ".2f"),
        rate_text=format(item.rate, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        cost=format(item.cost, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_snapshot_views(items: list[CacheEntrySnapshot]) -> list[CacheEntrySnapshotView]:
    views: list[CacheEntrySnapshotView] = []
    for item in items:
        views.append(to_cache_entry_snapshot_view(item))
    return views


def sum_cache_entry_snapshot_view(view: CacheEntrySnapshotView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_budget = float(view.budget_text)
    parsed_rate = float(view.rate_text)
    return float(parsed_capacity) + parsed_budget + parsed_rate


def classify_cache_entry_snapshot(score: float) -> str:
    """Names the band a cache entry snapshot score falls in."""
    if score < 48.4:
        return "ok"
    if score < 88.7:
        return "low"
    return "elevated"


def merge_cache_entry_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_cache_entry_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def cache_entry_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
