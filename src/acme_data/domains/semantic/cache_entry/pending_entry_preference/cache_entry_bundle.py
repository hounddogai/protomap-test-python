"""Cache entry bundles: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.digest.join_path_digest import JoinPathDigest
from acme_data.domains.semantic.join_path.digest.rolling_join_path_milestone import (
    rolling_join_path_milestone_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CacheEntryBundleStatus(StrEnum):
    """Where a cache entry bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CacheEntryBundle:
    """One cache entry bundle, with what the planners need to act on it."""

    code: str
    title: str
    starts_at: int
    margin: float
    notes: str
    drift: float
    status: CacheEntryBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryBundleStatus) -> bool:
        match self.status:
            case CacheEntryBundleStatus.DRAFT:
                match next_:
                    case CacheEntryBundleStatus.ACTIVE | CacheEntryBundleStatus.CLOSED:
                        return True
                return False
            case CacheEntryBundleStatus.PENDING:
                match next_:
                    case CacheEntryBundleStatus.SUSPENDED | CacheEntryBundleStatus.CLOSED:
                        return True
                return False
            case CacheEntryBundleStatus.ACTIVE:
                return next_ == CacheEntryBundleStatus.SUSPENDED or next_ == CacheEntryBundleStatus.CLOSED
            case CacheEntryBundleStatus.SUSPENDED:
                match next_:
                    case CacheEntryBundleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_volume(self) -> float:
        return round(float(self.starts_at) + self.margin, 2)

    def copy(self) -> CacheEntryBundle:
        return CacheEntryBundle(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            margin=self.margin,
            notes=self.notes,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cache_entry_bundle(code: str, title: str) -> CacheEntryBundle:
    """Starts a cache entry bundle in status draft."""
    return CacheEntryBundle(
        code=code,
        title=title,
        starts_at=0,
        margin=0.0,
        notes="",
        drift=0.0,
        status=CacheEntryBundleStatus.DRAFT,
    )


class CacheEntryBundleStore(Protocol):
    """Keeps cache entry bundles by code."""

    def find(self, code: str) -> CacheEntryBundle | None: ...

    def save(self, item: CacheEntryBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryBundle]: ...


@dataclass
class MemoryCacheEntryBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryBundle]
    order: list[str]

    def find(self, code: str) -> CacheEntryBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryBundle) -> None:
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

    def list(self) -> list[CacheEntryBundle]:
        out: list[CacheEntryBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_bundle_store() -> CacheEntryBundleStore:
    return MemoryCacheEntryBundleStore(items={}, order=[])


@dataclass
class CachedCacheEntryBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryBundleStore
    entries: dict[str, CacheEntryBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryBundle]:
        return self.inner.list()


def new_cached_cache_entry_bundle_store(
    inner: MemoryCacheEntryBundleStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryBundleStore:
    return CachedCacheEntryBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryBundleQuery:
    """Selects cache entry bundles. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryBundle]) -> list[CacheEntryBundle]:
        matched: list[CacheEntryBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_bundles(store: CacheEntryBundleStore, query: CacheEntryBundleQuery) -> list[CacheEntryBundle]:
    return query.apply(store.list())


def cache_entry_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cache_entry_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57795.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57795.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cache_entry_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_join_path_digests_for_bundle(items: list[JoinPathDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_cache_entry_bundles_from_digest(items: list[JoinPathDigest]) -> list[CacheEntryBundle]:
    out: list[CacheEntryBundle] = []
    for item in items:
        derived = new_cache_entry_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_cache_entry_bundle(item: CacheEntryBundle) -> float:
    return rolling_join_path_milestone_weight(1, True)
