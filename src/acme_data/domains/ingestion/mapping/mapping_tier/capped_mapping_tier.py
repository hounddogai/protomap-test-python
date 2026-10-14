"""Capped mapping tiers: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class CappedMappingTierStatus(StrEnum):
    """Where a capped mapping tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedMappingTier:
    """The record of a capped mapping tier and its current status."""

    code: str
    name: str
    starts_at: int
    currency: str
    null_ratio: float
    sample_rate: float
    row_count: int
    column: str
    label: str
    revision: int
    status: CappedMappingTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedMappingTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedMappingTierStatus) -> bool:
        match self.status:
            case CappedMappingTierStatus.CREATED:
                match next_:
                    case CappedMappingTierStatus.VALIDATED:
                        return True
                return False
            case CappedMappingTierStatus.VALIDATED:
                return next_ == CappedMappingTierStatus.PUBLISHED or next_ == CappedMappingTierStatus.RETIRED
            case CappedMappingTierStatus.PUBLISHED:
                return next_ == CappedMappingTierStatus.RETIRED
        return False

    def move_to(self, next_: CappedMappingTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped mapping tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.row_count) - self.sample_rate, 2)

    def copy(self) -> CappedMappingTier:
        return CappedMappingTier(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            currency=self.currency,
            null_ratio=self.null_ratio,
            sample_rate=self.sample_rate,
            row_count=self.row_count,
            column=self.column,
            label=self.label,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_mapping_tier(code: str, name: str) -> CappedMappingTier:
    """Starts a capped mapping tier in status created."""
    return CappedMappingTier(
        code=code,
        name=name,
        starts_at=0,
        currency="",
        null_ratio=0.0,
        sample_rate=0.0,
        row_count=0,
        column="",
        label="",
        revision=0,
        status=CappedMappingTierStatus.CREATED,
    )


class CappedMappingTierStore(Protocol):
    """Keeps capped mapping tiers by code."""

    def find(self, code: str) -> CappedMappingTier | None: ...

    def save(self, item: CappedMappingTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedMappingTier]: ...


@dataclass
class MemoryCappedMappingTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedMappingTier]
    order: list[str]

    def find(self, code: str) -> CappedMappingTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedMappingTier) -> None:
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

    def list(self) -> list[CappedMappingTier]:
        out: list[CappedMappingTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_mapping_tier_store() -> CappedMappingTierStore:
    return MemoryCappedMappingTierStore(items={}, order=[])


@dataclass
class CachedCappedMappingTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedMappingTierStore
    entries: dict[str, CappedMappingTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedMappingTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedMappingTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedMappingTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedMappingTier]:
        return self.inner.list()


def new_cached_capped_mapping_tier_store(
    inner: MemoryCappedMappingTierStore,
    ttl: int,
    clock: Clock,
) -> CappedMappingTierStore:
    return CachedCappedMappingTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedMappingTierQuery:
    """Selects capped mapping tiers. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedMappingTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedMappingTier]) -> list[CappedMappingTier]:
        matched: list[CappedMappingTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_mapping_tiers(
    store: CappedMappingTierStore,
    query: CappedMappingTierQuery,
) -> list[CappedMappingTier]:
    return query.apply(store.list())


class CappedMappingTierFactor(Protocol):
    """One step of the capped mapping tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedMappingTier, value: float) -> float: ...


@dataclass
class NameCappedMappingTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedMappingTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedMappingTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedMappingTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedMappingTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedMappingTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedMappingTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedMappingTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedMappingTierRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: CappedMappingTier, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CapCappedMappingTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedMappingTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedMappingTierEngine:
    """Runs the capped mapping tier steps in order and keeps a trace of each."""

    steps: list[CappedMappingTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedMappingTier) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[CappedMappingTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_mapping_tier_engine(flags: Registry) -> CappedMappingTierEngine:
    return CappedMappingTierEngine(
        steps=[NameCappedMappingTierAdjuster(factors={"online": 0.91, "south": 1.28}), FlaggedCappedMappingTierAdjuster(flags=flags, flag="capped-mapping-tier-pending", percent=-1.6), MinimumCappedMappingTierAdjuster(minimum=22.0), PercentCappedMappingTierAdjuster(percent=17.7), CappedMappingTierRevisionOffsetAdjuster(weight=0.81), CapCappedMappingTierAdjuster(cap=15057.0)],
        trace=[],
        floor=4.2,
        ceiling=64859.2,
    )


def merge_capped_mapping_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_capped_mapping_tier_code(code: str) -> str:
    """Puts a capped mapping tier code in its canonical CMT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CMT-"):
        return clean
    return f"CMT-{clean.replace(' ', '-')}"


def capped_mapping_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
