"""Exposure tiers: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExposureTierStatus(StrEnum):
    """Where a exposure tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureTier:
    """A exposure tier as the exposure team keeps it."""

    code: str
    title: str
    label: str
    external_ref: str
    reviewer: str
    feature_name: str
    ceiling: float
    freshness_hours: int
    locale: str
    ends_at: int
    threshold: float
    status: ExposureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureTierStatus) -> bool:
        match self.status:
            case ExposureTierStatus.NEW:
                match next_:
                    case ExposureTierStatus.RUNNING | ExposureTierStatus.FAILED:
                        return True
                return False
            case ExposureTierStatus.QUEUED:
                return next_ == ExposureTierStatus.FAILED
            case ExposureTierStatus.RUNNING:
                match next_:
                    case ExposureTierStatus.DONE | ExposureTierStatus.FAILED:
                        return True
                return False
            case ExposureTierStatus.DONE:
                match next_:
                    case ExposureTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(self.threshold + float(self.freshness_hours), 2)

    def copy(self) -> ExposureTier:
        return ExposureTier(
            code=self.code,
            title=self.title,
            label=self.label,
            external_ref=self.external_ref,
            reviewer=self.reviewer,
            feature_name=self.feature_name,
            ceiling=self.ceiling,
            freshness_hours=self.freshness_hours,
            locale=self.locale,
            ends_at=self.ends_at,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_exposure_tier(code: str, title: str) -> ExposureTier:
    """Starts a exposure tier in status new."""
    return ExposureTier(
        code=code,
        title=title,
        label="",
        external_ref="",
        reviewer="",
        feature_name="",
        ceiling=0.0,
        freshness_hours=0,
        locale="",
        ends_at=0,
        threshold=0.0,
        status=ExposureTierStatus.NEW,
    )


class ExposureTierStore(Protocol):
    """Keeps exposure tiers by code."""

    def find(self, code: str) -> ExposureTier | None: ...

    def save(self, item: ExposureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureTier]: ...


@dataclass
class MemoryExposureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureTier]
    order: list[str]

    def find(self, code: str) -> ExposureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureTier) -> None:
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

    def list(self) -> list[ExposureTier]:
        out: list[ExposureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_tier_store() -> ExposureTierStore:
    return MemoryExposureTierStore(items={}, order=[])


@dataclass
class CachedExposureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureTierStore
    entries: dict[str, ExposureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureTier]:
        return self.inner.list()


def new_cached_exposure_tier_store(inner: MemoryExposureTierStore, ttl: int, clock: Clock) -> ExposureTierStore:
    return CachedExposureTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureTierQuery:
    """Selects exposure tiers. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureTier) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureTier]) -> list[ExposureTier]:
        matched: list[ExposureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_tiers(store: ExposureTierStore, query: ExposureTierQuery) -> list[ExposureTier]:
    return query.apply(store.list())


def exposure_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_exposure_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_exposure_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.79
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
