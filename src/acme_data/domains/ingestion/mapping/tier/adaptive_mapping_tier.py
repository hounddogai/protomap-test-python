"""Adaptive mapping tiers: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AdaptiveMappingTierStatus(StrEnum):
    """Where a adaptive mapping tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveMappingTier:
    """A adaptive mapping tier. Its code is unique within a tenant."""

    code: str
    title: str
    reviewer: str
    name: str
    channel: str
    quantity: int
    status: AdaptiveMappingTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMappingTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMappingTierStatus) -> bool:
        match self.status:
            case AdaptiveMappingTierStatus.NEW:
                match next_:
                    case AdaptiveMappingTierStatus.DONE | AdaptiveMappingTierStatus.FAILED:
                        return True
                return False
            case AdaptiveMappingTierStatus.QUEUED:
                return next_ == AdaptiveMappingTierStatus.RUNNING
            case AdaptiveMappingTierStatus.RUNNING:
                return next_ == AdaptiveMappingTierStatus.DONE or next_ == AdaptiveMappingTierStatus.FAILED
            case AdaptiveMappingTierStatus.DONE:
                return next_ == AdaptiveMappingTierStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveMappingTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive mapping tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> AdaptiveMappingTier:
        return AdaptiveMappingTier(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            name=self.name,
            channel=self.channel,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_mapping_tier(code: str, title: str) -> AdaptiveMappingTier:
    """Starts a adaptive mapping tier in status new."""
    return AdaptiveMappingTier(
        code=code,
        title=title,
        reviewer="",
        name="",
        channel="",
        quantity=0,
        status=AdaptiveMappingTierStatus.NEW,
    )


class AdaptiveMappingTierStore(Protocol):
    """Keeps adaptive mapping tiers by code."""

    def find(self, code: str) -> AdaptiveMappingTier | None: ...

    def save(self, item: AdaptiveMappingTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveMappingTier]: ...


@dataclass
class MemoryAdaptiveMappingTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveMappingTier]
    order: list[str]

    def find(self, code: str) -> AdaptiveMappingTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveMappingTier) -> None:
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

    def list(self) -> list[AdaptiveMappingTier]:
        out: list[AdaptiveMappingTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_mapping_tier_store() -> AdaptiveMappingTierStore:
    return MemoryAdaptiveMappingTierStore(items={}, order=[])


@dataclass
class CachedAdaptiveMappingTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveMappingTierStore
    entries: dict[str, AdaptiveMappingTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveMappingTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveMappingTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveMappingTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveMappingTier]:
        return self.inner.list()


def new_cached_adaptive_mapping_tier_store(
    inner: MemoryAdaptiveMappingTierStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveMappingTierStore:
    return CachedAdaptiveMappingTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveMappingTierQuery:
    """Selects adaptive mapping tiers. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveMappingTier) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveMappingTier]) -> list[AdaptiveMappingTier]:
        matched: list[AdaptiveMappingTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_mapping_tiers(
    store: AdaptiveMappingTierStore,
    query: AdaptiveMappingTierQuery,
) -> list[AdaptiveMappingTier]:
    return query.apply(store.list())


def adaptive_mapping_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_mapping_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
