"""Cache entry notices: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryNoticeStatus(StrEnum):
    """Where a cache entry notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CacheEntryNotice:
    """A cache entry notice as the cache entry team keeps it."""

    code: str
    title: str
    null_ratio: float
    segment: str
    external_ref: str
    checksum: str
    expires_at: int
    weight: float
    attributes: dict[str, str]
    status: CacheEntryNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryNoticeStatus) -> bool:
        match self.status:
            case CacheEntryNoticeStatus.IDLE:
                return next_ == CacheEntryNoticeStatus.DRAINING
            case CacheEntryNoticeStatus.WARMING:
                return next_ == CacheEntryNoticeStatus.STOPPED
            case CacheEntryNoticeStatus.READY:
                match next_:
                    case CacheEntryNoticeStatus.DRAINING | CacheEntryNoticeStatus.STOPPED:
                        return True
                return False
            case CacheEntryNoticeStatus.DRAINING:
                match next_:
                    case CacheEntryNoticeStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.null_ratio + self.weight, 2)

    def copy(self) -> CacheEntryNotice:
        return CacheEntryNotice(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            segment=self.segment,
            external_ref=self.external_ref,
            checksum=self.checksum,
            expires_at=self.expires_at,
            weight=self.weight,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_cache_entry_notice(code: str, title: str) -> CacheEntryNotice:
    """Starts a cache entry notice in status idle."""
    return CacheEntryNotice(
        code=code,
        title=title,
        null_ratio=0.0,
        segment="",
        external_ref="",
        checksum="",
        expires_at=0,
        weight=0.0,
        attributes={},
        status=CacheEntryNoticeStatus.IDLE,
    )


class CacheEntryNoticeStore(Protocol):
    """Keeps cache entry notices by code."""

    def find(self, code: str) -> CacheEntryNotice | None: ...

    def save(self, item: CacheEntryNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryNotice]: ...


@dataclass
class MemoryCacheEntryNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryNotice]
    order: list[str]

    def find(self, code: str) -> CacheEntryNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryNotice) -> None:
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

    def list(self) -> list[CacheEntryNotice]:
        out: list[CacheEntryNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_notice_store() -> CacheEntryNoticeStore:
    return MemoryCacheEntryNoticeStore(items={}, order=[])


@dataclass
class CachedCacheEntryNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryNoticeStore
    entries: dict[str, CacheEntryNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryNotice]:
        return self.inner.list()


def new_cached_cache_entry_notice_store(
    inner: MemoryCacheEntryNoticeStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryNoticeStore:
    return CachedCacheEntryNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryNoticeQuery:
    """Selects cache entry notices. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryNotice) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryNotice]) -> list[CacheEntryNotice]:
        matched: list[CacheEntryNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_notices(store: CacheEntryNoticeStore, query: CacheEntryNoticeQuery) -> list[CacheEntryNotice]:
    return query.apply(store.list())


class CacheEntryNoticeModifier(Protocol):
    """One step of the cache entry notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryNotice, value: float) -> float: ...


@dataclass
class MinimumCacheEntryNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CacheEntryNoticeNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: CacheEntryNotice, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class FlaggedCacheEntryNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryNoticeEngine:
    """Runs the cache entry notice steps in order and keeps a trace of each."""

    steps: list[CacheEntryNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntryNotice) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[CacheEntryNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_notice_engine(flags: Registry) -> CacheEntryNoticeEngine:
    return CacheEntryNoticeEngine(
        steps=[MinimumCacheEntryNoticeAdjuster(minimum=26.8), CacheEntryNoticeNullRatioOffsetAdjuster(weight=0.39), FlaggedCacheEntryNoticeAdjuster(flags=flags, flag="cache-entry-notice-seasonal", percent=0.4)],
        trace=[],
        floor=4.9,
        ceiling=71126.5,
    )


@dataclass
class CacheEntryNoticeReport:
    """Totals of cache entry notices by segment."""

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


def build_cache_entry_notice_report(
    title: str,
    items: list[CacheEntryNotice],
    clock: Clock,
) -> CacheEntryNoticeReport:
    groups: dict[str, list[CacheEntryNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return CacheEntryNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_cache_entry_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cache_entry_notice(score: float) -> str:
    """Names the band a cache entry notice score falls in."""
    if score < 10.8:
        return "high"
    if score < 14.7:
        return "elevated"
    if score < 98.1:
        return "low"
    return "watch"


def probe_cache_entry_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
