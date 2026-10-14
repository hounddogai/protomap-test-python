"""Cache entry rollups: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.tier.cache_entry_allocation import CacheEntryAllocation
from acme_data.domains.semantic.cache_entry.tier.cache_entry_tier import classify_cache_entry_tier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryRollupStatus(StrEnum):
    """Where a cache entry rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CacheEntryRollup:
    """A cache entry rollup as the cache entry team keeps it."""

    code: str
    title: str
    minimum: float
    threshold: float
    limit: int
    budget: float
    dataset_id: str
    notes: str
    attributes: dict[str, str]
    ends_at: int
    watermark: int
    status: CacheEntryRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryRollupStatus) -> bool:
        match self.status:
            case CacheEntryRollupStatus.DRAFT:
                return next_ == CacheEntryRollupStatus.ACTIVE
            case CacheEntryRollupStatus.PENDING:
                return next_ == CacheEntryRollupStatus.SUSPENDED or next_ == CacheEntryRollupStatus.CLOSED
            case CacheEntryRollupStatus.ACTIVE:
                return next_ == CacheEntryRollupStatus.SUSPENDED
            case CacheEntryRollupStatus.SUSPENDED:
                return next_ == CacheEntryRollupStatus.CLOSED
        return False

    def move_to(self, next_: CacheEntryRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.limit) - self.minimum, 2)

    def copy(self) -> CacheEntryRollup:
        return CacheEntryRollup(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            threshold=self.threshold,
            limit=self.limit,
            budget=self.budget,
            dataset_id=self.dataset_id,
            notes=self.notes,
            attributes=self.attributes,
            ends_at=self.ends_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cache_entry_rollup(code: str, title: str) -> CacheEntryRollup:
    """Starts a cache entry rollup in status draft."""
    return CacheEntryRollup(
        code=code,
        title=title,
        minimum=0.0,
        threshold=0.0,
        limit=0,
        budget=0.0,
        dataset_id="",
        notes="",
        attributes={},
        ends_at=0,
        watermark=0,
        status=CacheEntryRollupStatus.DRAFT,
    )


class CacheEntryRollupStore(Protocol):
    """Keeps cache entry rollups by code."""

    def find(self, code: str) -> CacheEntryRollup | None: ...

    def save(self, item: CacheEntryRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryRollup]: ...


@dataclass
class MemoryCacheEntryRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryRollup]
    order: list[str]

    def find(self, code: str) -> CacheEntryRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryRollup) -> None:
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

    def list(self) -> list[CacheEntryRollup]:
        out: list[CacheEntryRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_rollup_store() -> CacheEntryRollupStore:
    return MemoryCacheEntryRollupStore(items={}, order=[])


@dataclass
class CachedCacheEntryRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryRollupStore
    entries: dict[str, CacheEntryRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryRollup]:
        return self.inner.list()


def new_cached_cache_entry_rollup_store(
    inner: MemoryCacheEntryRollupStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryRollupStore:
    return CachedCacheEntryRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryRollupQuery:
    """Selects cache entry rollups. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryRollup]) -> list[CacheEntryRollup]:
        matched: list[CacheEntryRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_rollups(store: CacheEntryRollupStore, query: CacheEntryRollupQuery) -> list[CacheEntryRollup]:
    return query.apply(store.list())


class CacheEntryRollupModifier(Protocol):
    """One step of the cache entry rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryRollup, value: float) -> float: ...


@dataclass
class CacheEntryRollupLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: CacheEntryRollup, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class FlaggedCacheEntryRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCacheEntryRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCacheEntryRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleCacheEntryRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CacheEntryRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CacheEntryRollupEngine:
    """Runs the cache entry rollup steps in order and keeps a trace of each."""

    steps: list[CacheEntryRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CacheEntryRollup) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[CacheEntryRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cache_entry_rollup_engine(flags: Registry) -> CacheEntryRollupEngine:
    return CacheEntryRollupEngine(
        steps=[CacheEntryRollupLimitOffsetAdjuster(weight=0.99), FlaggedCacheEntryRollupAdjuster(flags=flags, flag="cache-entry-rollup-rolling", percent=5.4), PercentCacheEntryRollupAdjuster(percent=3.5), MinimumCacheEntryRollupAdjuster(minimum=44.5), TitleCacheEntryRollupAdjuster(factors={"west": 0.89, "central": 1.39, "east": 1.34})],
        trace=[],
        floor=3.7,
        ceiling=94344.7,
    )


@dataclass
class CacheEntryRollupReport:
    """Totals of cache entry rollups by title."""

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


def build_cache_entry_rollup_report(
    title: str,
    items: list[CacheEntryRollup],
    clock: Clock,
) -> CacheEntryRollupReport:
    groups: dict[str, list[CacheEntryRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return CacheEntryRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_cache_entry_rollup(score: float) -> str:
    """Names the band a cache entry rollup score falls in."""
    if score < 19.0:
        return "watch"
    if score < 37.1:
        return "low"
    if score < 84.0:
        return "high"
    if score < 95.5:
        return "ok"
    return "minimal"


def cache_entry_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def cache_entry_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_cache_entry_allocations_for_rollup(items: list[CacheEntryAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_cache_entry_rollups_from_allocation(items: list[CacheEntryAllocation]) -> list[CacheEntryRollup]:
    out: list[CacheEntryRollup] = []
    for item in items:
        derived = new_cache_entry_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_cache_entry_rollup(item: CacheEntryRollup) -> str:
    return classify_cache_entry_tier(item.net_total())
