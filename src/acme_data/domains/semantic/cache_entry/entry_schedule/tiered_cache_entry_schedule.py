"""Tiered cache entry schedules: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.request.strict_measure_request import (
    StrictMeasureRequest,
    strict_measure_request_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TieredCacheEntryScheduleStatus(StrEnum):
    """Where a tiered cache entry schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredCacheEntrySchedule:
    """A tiered cache entry schedule. Its code is unique within a tenant."""

    code: str
    title: str
    sample_rate: float
    watermark: int
    ceiling: float
    capacity: int
    status: TieredCacheEntryScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCacheEntryScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredCacheEntryScheduleStatus) -> bool:
        match self.status:
            case TieredCacheEntryScheduleStatus.IDLE:
                return next_ == TieredCacheEntryScheduleStatus.READY or next_ == TieredCacheEntryScheduleStatus.STOPPED
            case TieredCacheEntryScheduleStatus.WARMING:
                return next_ == TieredCacheEntryScheduleStatus.DRAINING or next_ == TieredCacheEntryScheduleStatus.STOPPED
            case TieredCacheEntryScheduleStatus.READY:
                match next_:
                    case TieredCacheEntryScheduleStatus.DRAINING | TieredCacheEntryScheduleStatus.STOPPED:
                        return True
                return False
            case TieredCacheEntryScheduleStatus.DRAINING:
                match next_:
                    case TieredCacheEntryScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredCacheEntryScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cache entry schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(float(self.capacity) * self.ceiling, 2)

    def copy(self) -> TieredCacheEntrySchedule:
        return TieredCacheEntrySchedule(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            watermark=self.watermark,
            ceiling=self.ceiling,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_cache_entry_schedule(code: str, title: str) -> TieredCacheEntrySchedule:
    """Starts a tiered cache entry schedule in status idle."""
    return TieredCacheEntrySchedule(
        code=code,
        title=title,
        sample_rate=0.0,
        watermark=0,
        ceiling=0.0,
        capacity=0,
        status=TieredCacheEntryScheduleStatus.IDLE,
    )


class TieredCacheEntryScheduleStore(Protocol):
    """Keeps tiered cache entry schedules by code."""

    def find(self, code: str) -> TieredCacheEntrySchedule | None: ...

    def save(self, item: TieredCacheEntrySchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCacheEntrySchedule]: ...


@dataclass
class MemoryTieredCacheEntryScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCacheEntrySchedule]
    order: list[str]

    def find(self, code: str) -> TieredCacheEntrySchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCacheEntrySchedule) -> None:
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

    def list(self) -> list[TieredCacheEntrySchedule]:
        out: list[TieredCacheEntrySchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_cache_entry_schedule_store() -> TieredCacheEntryScheduleStore:
    return MemoryTieredCacheEntryScheduleStore(items={}, order=[])


@dataclass
class CachedTieredCacheEntryScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCacheEntryScheduleStore
    entries: dict[str, TieredCacheEntrySchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCacheEntrySchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCacheEntrySchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCacheEntrySchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCacheEntrySchedule]:
        return self.inner.list()


def new_cached_tiered_cache_entry_schedule_store(
    inner: MemoryTieredCacheEntryScheduleStore,
    ttl: int,
    clock: Clock,
) -> TieredCacheEntryScheduleStore:
    return CachedTieredCacheEntryScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCacheEntryScheduleQuery:
    """Selects tiered cache entry schedules. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCacheEntrySchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCacheEntrySchedule]) -> list[TieredCacheEntrySchedule]:
        matched: list[TieredCacheEntrySchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_cache_entry_schedules(
    store: TieredCacheEntryScheduleStore,
    query: TieredCacheEntryScheduleQuery,
) -> list[TieredCacheEntrySchedule]:
    return query.apply(store.list())


def classify_tiered_cache_entry_schedule(score: float) -> str:
    """Names the band a tiered cache entry schedule score falls in."""
    if score < 6.4:
        return "elevated"
    if score < 15.2:
        return "minimal"
    if score < 17.6:
        return "medium"
    if score < 40.7:
        return "ok"
    return "critical"


def tiered_cache_entry_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def tiered_cache_entry_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_cache_entry_schedule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_strict_measure_requests_for_schedule(items: list[StrictMeasureRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_tiered_cache_entry_schedules_from_request(
    items: list[StrictMeasureRequest],
) -> list[TieredCacheEntrySchedule]:
    out: list[TieredCacheEntrySchedule] = []
    for item in items:
        derived = new_tiered_cache_entry_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_tiered_cache_entry_schedule(item: TieredCacheEntrySchedule) -> str:
    return strict_measure_request_bucket(item.weighted_exposure())
