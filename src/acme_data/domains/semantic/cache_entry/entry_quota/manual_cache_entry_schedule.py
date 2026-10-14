"""Manual cache entry schedules: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ManualCacheEntryScheduleStatus(StrEnum):
    """Where a manual cache entry schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualCacheEntrySchedule:
    """One manual cache entry schedule, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    version: int
    sequence: int
    phone: str
    status: ManualCacheEntryScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCacheEntryScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualCacheEntryScheduleStatus) -> bool:
        match self.status:
            case ManualCacheEntryScheduleStatus.OPEN:
                match next_:
                    case ManualCacheEntryScheduleStatus.RESOLVED:
                        return True
                return False
            case ManualCacheEntryScheduleStatus.IN_REVIEW:
                return next_ == ManualCacheEntryScheduleStatus.ARCHIVED
            case ManualCacheEntryScheduleStatus.RESOLVED:
                match next_:
                    case ManualCacheEntryScheduleStatus.REOPENED | ManualCacheEntryScheduleStatus.ARCHIVED:
                        return True
                return False
            case ManualCacheEntryScheduleStatus.REOPENED:
                match next_:
                    case ManualCacheEntryScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualCacheEntryScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cache entry schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) * float(self.version), 2)

    def copy(self) -> ManualCacheEntrySchedule:
        return ManualCacheEntrySchedule(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            version=self.version,
            sequence=self.sequence,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_cache_entry_schedule(code: str, label: str) -> ManualCacheEntrySchedule:
    """Starts a manual cache entry schedule in status open."""
    return ManualCacheEntrySchedule(
        code=code,
        label=label,
        freshness_hours=0,
        version=0,
        sequence=0,
        phone="",
        status=ManualCacheEntryScheduleStatus.OPEN,
    )


class ManualCacheEntryScheduleStore(Protocol):
    """Keeps manual cache entry schedules by code."""

    def find(self, code: str) -> ManualCacheEntrySchedule | None: ...

    def save(self, item: ManualCacheEntrySchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCacheEntrySchedule]: ...


@dataclass
class MemoryManualCacheEntryScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCacheEntrySchedule]
    order: list[str]

    def find(self, code: str) -> ManualCacheEntrySchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCacheEntrySchedule) -> None:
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

    def list(self) -> list[ManualCacheEntrySchedule]:
        out: list[ManualCacheEntrySchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cache_entry_schedule_store() -> ManualCacheEntryScheduleStore:
    return MemoryManualCacheEntryScheduleStore(items={}, order=[])


@dataclass
class CachedManualCacheEntryScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCacheEntryScheduleStore
    entries: dict[str, ManualCacheEntrySchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCacheEntrySchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCacheEntrySchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCacheEntrySchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCacheEntrySchedule]:
        return self.inner.list()


def new_cached_manual_cache_entry_schedule_store(
    inner: MemoryManualCacheEntryScheduleStore,
    ttl: int,
    clock: Clock,
) -> ManualCacheEntryScheduleStore:
    return CachedManualCacheEntryScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCacheEntryScheduleQuery:
    """Selects manual cache entry schedules. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCacheEntrySchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCacheEntrySchedule]) -> list[ManualCacheEntrySchedule]:
        matched: list[ManualCacheEntrySchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cache_entry_schedules(
    store: ManualCacheEntryScheduleStore,
    query: ManualCacheEntryScheduleQuery,
) -> list[ManualCacheEntrySchedule]:
    return query.apply(store.list())


class ManualCacheEntryScheduleFactor(Protocol):
    """One step of the manual cache entry schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCacheEntrySchedule, value: float) -> float: ...


@dataclass
class TieredManualCacheEntryScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCacheEntrySchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualCacheEntryScheduleSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ManualCacheEntrySchedule, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class LabelManualCacheEntryScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualCacheEntrySchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualCacheEntryScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualCacheEntrySchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualCacheEntryScheduleEngine:
    """Runs the manual cache entry schedule steps in order and keeps a trace of each."""

    steps: list[ManualCacheEntryScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualCacheEntrySchedule) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCacheEntrySchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_cache_entry_schedule_engine() -> ManualCacheEntryScheduleEngine:
    return ManualCacheEntryScheduleEngine(
        steps=[TieredManualCacheEntryScheduleAdjuster(bounds=[1178.0, 3433.0, 5208.0], rates=[0.91, 0.99, 0.88]), ManualCacheEntryScheduleSequenceOffsetAdjuster(weight=0.93), LabelManualCacheEntryScheduleAdjuster(factors={"online": 0.98, "west": 1.37, "central": 1.03}), MinimumManualCacheEntryScheduleAdjuster(minimum=5.9)],
        trace=[],
        floor=3.9,
        ceiling=66557.5,
    )


def normalize_manual_cache_entry_schedule_code(code: str) -> str:
    """Puts a manual cache entry schedule code in its canonical MCES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCES-"):
        return clean
    return f"MCES-{clean.replace(' ', '-')}"


def classify_manual_cache_entry_schedule(score: float) -> str:
    """Names the band a manual cache entry schedule score falls in."""
    if score < 56.9:
        return "minimal"
    if score < 70.2:
        return "critical"
    if score < 92.8:
        return "watch"
    return "medium"
