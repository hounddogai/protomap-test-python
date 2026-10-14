"""Cache entry milestones: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CacheEntryMilestoneStatus(StrEnum):
    """Where a cache entry milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CacheEntryMilestone:
    """A cache entry milestone as the cache entry team keeps it."""

    code: str
    name: str
    null_ratio: float
    accuracy: float
    contact_email: str
    phone: str
    status: CacheEntryMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryMilestoneStatus) -> bool:
        match self.status:
            case CacheEntryMilestoneStatus.DRAFT:
                match next_:
                    case CacheEntryMilestoneStatus.PENDING:
                        return True
                return False
            case CacheEntryMilestoneStatus.PENDING:
                match next_:
                    case CacheEntryMilestoneStatus.ACTIVE | CacheEntryMilestoneStatus.CLOSED:
                        return True
                return False
            case CacheEntryMilestoneStatus.ACTIVE:
                return next_ == CacheEntryMilestoneStatus.SUSPENDED or next_ == CacheEntryMilestoneStatus.CLOSED
            case CacheEntryMilestoneStatus.SUSPENDED:
                return next_ == CacheEntryMilestoneStatus.CLOSED
        return False

    def move_to(self, next_: CacheEntryMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(self.accuracy + self.null_ratio, 2)

    def copy(self) -> CacheEntryMilestone:
        return CacheEntryMilestone(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            accuracy=self.accuracy,
            contact_email=self.contact_email,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cache_entry_milestone(code: str, name: str) -> CacheEntryMilestone:
    """Starts a cache entry milestone in status draft."""
    return CacheEntryMilestone(
        code=code,
        name=name,
        null_ratio=0.0,
        accuracy=0.0,
        contact_email="",
        phone="",
        status=CacheEntryMilestoneStatus.DRAFT,
    )


class CacheEntryMilestoneStore(Protocol):
    """Keeps cache entry milestones by code."""

    def find(self, code: str) -> CacheEntryMilestone | None: ...

    def save(self, item: CacheEntryMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryMilestone]: ...


@dataclass
class MemoryCacheEntryMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryMilestone]
    order: list[str]

    def find(self, code: str) -> CacheEntryMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryMilestone) -> None:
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

    def list(self) -> list[CacheEntryMilestone]:
        out: list[CacheEntryMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_milestone_store() -> CacheEntryMilestoneStore:
    return MemoryCacheEntryMilestoneStore(items={}, order=[])


@dataclass
class CachedCacheEntryMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryMilestoneStore
    entries: dict[str, CacheEntryMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryMilestone]:
        return self.inner.list()


def new_cached_cache_entry_milestone_store(
    inner: MemoryCacheEntryMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryMilestoneStore:
    return CachedCacheEntryMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryMilestoneQuery:
    """Selects cache entry milestones. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryMilestone]) -> list[CacheEntryMilestone]:
        matched: list[CacheEntryMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_milestones(
    store: CacheEntryMilestoneStore,
    query: CacheEntryMilestoneQuery,
) -> list[CacheEntryMilestone]:
    return query.apply(store.list())


class CacheEntryMilestoneFactor(Protocol):
    """One step of the cache entry milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryMilestone, value: float) -> float: ...


@dataclass
class CapCacheEntryMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CacheEntryMilestoneNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: CacheEntryMilestone, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingCacheEntryMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCacheEntryMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCacheEntryMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryMilestoneEngine:
    """Runs the cache entry milestone steps in order and keeps a trace of each."""

    steps: list[CacheEntryMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryMilestone) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_milestone_engine(flags: Registry) -> CacheEntryMilestoneEngine:
    return CacheEntryMilestoneEngine(
        steps=[CapCacheEntryMilestoneAdjuster(cap=31925.0), CacheEntryMilestoneNullRatioOffsetAdjuster(weight=1.95), RoundingCacheEntryMilestoneAdjuster(step=0.05), FlaggedCacheEntryMilestoneAdjuster(flags=flags, flag="cache-entry-milestone-adaptive", percent=-4.5), PercentCacheEntryMilestoneAdjuster(percent=16.8)],
        trace=[],
        floor=3.3,
        ceiling=26892.2,
    )


def cache_entry_milestone_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_cache_entry_milestone_code(code: str) -> str:
    """Puts a cache entry milestone code in its canonical CEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEM-"):
        return clean
    return f"CEM-{clean.replace(' ', '-')}"


def cache_entry_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82173.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82173.0:
            break
        spent += amount
        accepted += 1
    return accepted
