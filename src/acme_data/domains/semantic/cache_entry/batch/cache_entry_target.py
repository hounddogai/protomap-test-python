"""Cache entry targets: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class CacheEntryTargetStatus(StrEnum):
    """Where a cache entry target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CacheEntryTarget:
    """The record of a cache entry target and its current status."""

    code: str
    name: str
    category: str
    amount: float
    attempts: int
    status: CacheEntryTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryTargetStatus) -> bool:
        match self.status:
            case CacheEntryTargetStatus.PLANNED:
                return next_ == CacheEntryTargetStatus.COMPLETED or next_ == CacheEntryTargetStatus.CANCELLED
            case CacheEntryTargetStatus.SCHEDULED:
                match next_:
                    case CacheEntryTargetStatus.IN_PROGRESS:
                        return True
                return False
            case CacheEntryTargetStatus.IN_PROGRESS:
                return next_ == CacheEntryTargetStatus.COMPLETED
            case CacheEntryTargetStatus.COMPLETED:
                match next_:
                    case CacheEntryTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry target'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.amount - float(self.attempts), 2)

    def copy(self) -> CacheEntryTarget:
        return CacheEntryTarget(
            code=self.code,
            name=self.name,
            category=self.category,
            amount=self.amount,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cache_entry_target(code: str, name: str) -> CacheEntryTarget:
    """Starts a cache entry target in status planned."""
    return CacheEntryTarget(
        code=code,
        name=name,
        category="",
        amount=0.0,
        attempts=0,
        status=CacheEntryTargetStatus.PLANNED,
    )


class CacheEntryTargetStore(Protocol):
    """Keeps cache entry targets by code."""

    def find(self, code: str) -> CacheEntryTarget | None: ...

    def save(self, item: CacheEntryTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryTarget]: ...


@dataclass
class MemoryCacheEntryTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryTarget]
    order: list[str]

    def find(self, code: str) -> CacheEntryTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryTarget) -> None:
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

    def list(self) -> list[CacheEntryTarget]:
        out: list[CacheEntryTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_target_store() -> CacheEntryTargetStore:
    return MemoryCacheEntryTargetStore(items={}, order=[])


@dataclass
class CachedCacheEntryTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryTargetStore
    entries: dict[str, CacheEntryTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryTarget]:
        return self.inner.list()


def new_cached_cache_entry_target_store(
    inner: MemoryCacheEntryTargetStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryTargetStore:
    return CachedCacheEntryTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryTargetQuery:
    """Selects cache entry targets. Empty fields match all."""

    category: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryTarget]) -> list[CacheEntryTarget]:
        matched: list[CacheEntryTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_targets(store: CacheEntryTargetStore, query: CacheEntryTargetQuery) -> list[CacheEntryTarget]:
    return query.apply(store.list())


class CacheEntryTargetStep(Protocol):
    """One step of the cache entry target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryTarget, value: float) -> float: ...


@dataclass
class FlaggedCacheEntryTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCacheEntryTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryCacheEntryTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CacheEntryTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CacheEntryTargetEngine:
    """Runs the cache entry target steps in order and keeps a trace of each."""

    steps: list[CacheEntryTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntryTarget) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_target_engine(flags: Registry) -> CacheEntryTargetEngine:
    return CacheEntryTargetEngine(
        steps=[FlaggedCacheEntryTargetAdjuster(flags=flags, flag="cache-entry-target-default", percent=-3.0), CapCacheEntryTargetAdjuster(cap=34865.0), CategoryCacheEntryTargetAdjuster(factors={"retail": 0.72, "online": 0.75, "west": 0.7})],
        trace=[],
        floor=0.4,
        ceiling=90883.8,
    )


@dataclass
class CacheEntryTargetView:
    """How screens and exports show a cache entry target."""

    code: str
    name_text: str
    category_text: str
    amount: str
    attempts: str
    status_label: str


def to_cache_entry_target_view(item: CacheEntryTarget) -> CacheEntryTargetView:
    return CacheEntryTargetView(
        code=item.code,
        name_text=item.name,
        category_text=item.category,
        amount=format(item.amount, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_target_views(items: list[CacheEntryTarget]) -> list[CacheEntryTargetView]:
    views: list[CacheEntryTargetView] = []
    for item in items:
        views.append(to_cache_entry_target_view(item))
    return views


def sum_cache_entry_target_view(view: CacheEntryTargetView) -> float:
    parsed_amount = float(view.amount)
    parsed_attempts = int(view.attempts)
    return parsed_amount + float(parsed_attempts)


def cache_entry_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def cache_entry_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cache_entry_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
