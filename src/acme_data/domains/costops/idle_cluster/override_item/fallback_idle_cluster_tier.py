"""Fallback idle cluster tiers: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackIdleClusterTierStatus(StrEnum):
    """Where a fallback idle cluster tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackIdleClusterTier:
    """A fallback idle cluster tier as the idle cluster team keeps it."""

    code: str
    title: str
    margin: float
    ceiling: float
    partition: str
    starts_at: int
    amount: float
    pinned: bool
    ratio: float
    external_ref: str
    status: FallbackIdleClusterTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackIdleClusterTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackIdleClusterTierStatus) -> bool:
        match self.status:
            case FallbackIdleClusterTierStatus.NEW:
                match next_:
                    case FallbackIdleClusterTierStatus.RUNNING | FallbackIdleClusterTierStatus.FAILED:
                        return True
                return False
            case FallbackIdleClusterTierStatus.QUEUED:
                return next_ == FallbackIdleClusterTierStatus.RUNNING or next_ == FallbackIdleClusterTierStatus.DONE
            case FallbackIdleClusterTierStatus.RUNNING:
                match next_:
                    case FallbackIdleClusterTierStatus.DONE | FallbackIdleClusterTierStatus.FAILED:
                        return True
                return False
            case FallbackIdleClusterTierStatus.DONE:
                match next_:
                    case FallbackIdleClusterTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackIdleClusterTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback idle cluster tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback idle cluster tier'} {self.code}"

    def net_total(self) -> float:
        return round(self.amount * self.ratio, 2)

    def copy(self) -> FallbackIdleClusterTier:
        return FallbackIdleClusterTier(
            code=self.code,
            title=self.title,
            margin=self.margin,
            ceiling=self.ceiling,
            partition=self.partition,
            starts_at=self.starts_at,
            amount=self.amount,
            pinned=self.pinned,
            ratio=self.ratio,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_idle_cluster_tier(code: str, title: str) -> FallbackIdleClusterTier:
    """Starts a fallback idle cluster tier in status new."""
    return FallbackIdleClusterTier(
        code=code,
        title=title,
        margin=0.0,
        ceiling=0.0,
        partition="",
        starts_at=0,
        amount=0.0,
        pinned=False,
        ratio=0.0,
        external_ref="",
        status=FallbackIdleClusterTierStatus.NEW,
    )


class FallbackIdleClusterTierStore(Protocol):
    """Keeps fallback idle cluster tiers by code."""

    def find(self, code: str) -> FallbackIdleClusterTier | None: ...

    def save(self, item: FallbackIdleClusterTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackIdleClusterTier]: ...


@dataclass
class MemoryFallbackIdleClusterTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackIdleClusterTier]
    order: list[str]

    def find(self, code: str) -> FallbackIdleClusterTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackIdleClusterTier) -> None:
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

    def list(self) -> list[FallbackIdleClusterTier]:
        out: list[FallbackIdleClusterTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_idle_cluster_tier_store() -> FallbackIdleClusterTierStore:
    return MemoryFallbackIdleClusterTierStore(items={}, order=[])


@dataclass
class CachedFallbackIdleClusterTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackIdleClusterTierStore
    entries: dict[str, FallbackIdleClusterTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackIdleClusterTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackIdleClusterTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackIdleClusterTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackIdleClusterTier]:
        return self.inner.list()


def new_cached_fallback_idle_cluster_tier_store(
    inner: MemoryFallbackIdleClusterTierStore,
    ttl: int,
    clock: Clock,
) -> FallbackIdleClusterTierStore:
    return CachedFallbackIdleClusterTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackIdleClusterTierQuery:
    """Selects fallback idle cluster tiers. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackIdleClusterTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackIdleClusterTier]) -> list[FallbackIdleClusterTier]:
        matched: list[FallbackIdleClusterTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_idle_cluster_tiers(
    store: FallbackIdleClusterTierStore,
    query: FallbackIdleClusterTierQuery,
) -> list[FallbackIdleClusterTier]:
    return query.apply(store.list())


class FallbackIdleClusterTierFactor(Protocol):
    """One step of the fallback idle cluster tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackIdleClusterTier, value: float) -> float: ...


@dataclass
class TieredFallbackIdleClusterTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackIdleClusterTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFallbackIdleClusterTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackIdleClusterTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumFallbackIdleClusterTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackIdleClusterTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackIdleClusterTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackIdleClusterTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackIdleClusterTierRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: FallbackIdleClusterTier, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class CapFallbackIdleClusterTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackIdleClusterTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackIdleClusterTierEngine:
    """Runs the fallback idle cluster tier steps in order and keeps a trace of each."""

    steps: list[FallbackIdleClusterTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackIdleClusterTier) -> float:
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

    def evaluate_all(self, items: list[FallbackIdleClusterTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_idle_cluster_tier_engine(flags: Registry) -> FallbackIdleClusterTierEngine:
    return FallbackIdleClusterTierEngine(
        steps=[TieredFallbackIdleClusterTierAdjuster(bounds=[7536.0, 7874.0], rates=[1.17, 1.01]), RoundingFallbackIdleClusterTierAdjuster(step=0.5), MinimumFallbackIdleClusterTierAdjuster(minimum=29.5), FlaggedFallbackIdleClusterTierAdjuster(flags=flags, flag="fallback-idle-cluster-tier-manual", percent=1.5), FallbackIdleClusterTierRatioOffsetAdjuster(weight=1.14), CapFallbackIdleClusterTierAdjuster(cap=7932.0)],
        trace=[],
        floor=2.1,
        ceiling=18307.0,
    )


def fallback_idle_cluster_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def fallback_idle_cluster_tier_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
