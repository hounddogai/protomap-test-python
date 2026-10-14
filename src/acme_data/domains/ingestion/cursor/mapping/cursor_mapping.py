"""Cursor mappings: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CursorMappingStatus(StrEnum):
    """Where a cursor mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorMapping:
    """The record of a cursor mapping and its current status."""

    code: str
    name: str
    version: int
    ratio: float
    watermark: int
    owner_id: str
    priority: int
    feature_name: str
    expires_at: int
    sequence: int
    locale: str
    status: CursorMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorMappingStatus) -> bool:
        match self.status:
            case CursorMappingStatus.CREATED:
                match next_:
                    case CursorMappingStatus.RETIRED:
                        return True
                return False
            case CursorMappingStatus.VALIDATED:
                return next_ == CursorMappingStatus.PUBLISHED or next_ == CursorMappingStatus.RETIRED
            case CursorMappingStatus.PUBLISHED:
                match next_:
                    case CursorMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'cursor mapping'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.watermark) * float(self.sequence), 2)

    def copy(self) -> CursorMapping:
        return CursorMapping(
            code=self.code,
            name=self.name,
            version=self.version,
            ratio=self.ratio,
            watermark=self.watermark,
            owner_id=self.owner_id,
            priority=self.priority,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            sequence=self.sequence,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_cursor_mapping(code: str, name: str) -> CursorMapping:
    """Starts a cursor mapping in status created."""
    return CursorMapping(
        code=code,
        name=name,
        version=0,
        ratio=0.0,
        watermark=0,
        owner_id="",
        priority=0,
        feature_name="",
        expires_at=0,
        sequence=0,
        locale="",
        status=CursorMappingStatus.CREATED,
    )


class CursorMappingStore(Protocol):
    """Keeps cursor mappings by code."""

    def find(self, code: str) -> CursorMapping | None: ...

    def save(self, item: CursorMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorMapping]: ...


@dataclass
class MemoryCursorMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorMapping]
    order: list[str]

    def find(self, code: str) -> CursorMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorMapping) -> None:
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

    def list(self) -> list[CursorMapping]:
        out: list[CursorMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_mapping_store() -> CursorMappingStore:
    return MemoryCursorMappingStore(items={}, order=[])


@dataclass
class CachedCursorMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorMappingStore
    entries: dict[str, CursorMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorMapping]:
        return self.inner.list()


def new_cached_cursor_mapping_store(inner: MemoryCursorMappingStore, ttl: int, clock: Clock) -> CursorMappingStore:
    return CachedCursorMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorMappingQuery:
    """Selects cursor mappings. Empty fields match all."""

    locale: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorMapping]) -> list[CursorMapping]:
        matched: list[CursorMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_mappings(store: CursorMappingStore, query: CursorMappingQuery) -> list[CursorMapping]:
    return query.apply(store.list())


class CursorMappingModifier(Protocol):
    """One step of the cursor mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorMapping, value: float) -> float: ...


@dataclass
class PercentCursorMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CursorMappingPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: CursorMapping, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredCursorMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCursorMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CursorMappingEngine:
    """Runs the cursor mapping steps in order and keeps a trace of each."""

    steps: list[CursorMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CursorMapping) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[CursorMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cursor_mapping_engine() -> CursorMappingEngine:
    return CursorMappingEngine(
        steps=[PercentCursorMappingAdjuster(percent=-20.6), CursorMappingPriorityOffsetAdjuster(weight=1.45), TieredCursorMappingAdjuster(bounds=[3154.0, 3938.0, 6018.0], rates=[0.83, 1.02, 1.02]), MinimumCursorMappingAdjuster(minimum=9.9)],
        trace=[],
        floor=2.4,
        ceiling=64110.9,
    )


def cursor_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_cursor_mapping_code(code: str) -> str:
    """Puts a cursor mapping code in its canonical CM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CM-"):
        return clean
    return f"CM-{clean.replace(' ', '-')}"


def cursor_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_cursor_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
