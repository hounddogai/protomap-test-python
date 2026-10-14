"""Storage tier records: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.checkpoint.scheduled_storage_tier_notice import (
    ScheduledStorageTierNotice,
)
from acme_data.domains.costops.storage_tier.checkpoint.storage_tier_checkpoint import storage_tier_checkpoint_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StorageTierRecordStatus(StrEnum):
    """Where a storage tier record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StorageTierRecord:
    """A storage tier record. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    category: str
    column: str
    freshness_hours: int
    locale: str
    status: StorageTierRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierRecordStatus) -> bool:
        match self.status:
            case StorageTierRecordStatus.REQUESTED:
                return next_ == StorageTierRecordStatus.REVOKED or next_ == StorageTierRecordStatus.EXPIRED
            case StorageTierRecordStatus.GRANTED:
                match next_:
                    case StorageTierRecordStatus.REVOKED | StorageTierRecordStatus.EXPIRED:
                        return True
                return False
            case StorageTierRecordStatus.REVOKED:
                return next_ == StorageTierRecordStatus.EXPIRED
        return False

    def move_to(self, next_: StorageTierRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_load(self) -> float:
        return round(float(self.freshness_hours) * float(self.limit), 2)

    def copy(self) -> StorageTierRecord:
        return StorageTierRecord(
            code=self.code,
            name=self.name,
            limit=self.limit,
            category=self.category,
            column=self.column,
            freshness_hours=self.freshness_hours,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_storage_tier_record(code: str, name: str) -> StorageTierRecord:
    """Starts a storage tier record in status requested."""
    return StorageTierRecord(
        code=code,
        name=name,
        limit=0,
        category="",
        column="",
        freshness_hours=0,
        locale="",
        status=StorageTierRecordStatus.REQUESTED,
    )


class StorageTierRecordStore(Protocol):
    """Keeps storage tier records by code."""

    def find(self, code: str) -> StorageTierRecord | None: ...

    def save(self, item: StorageTierRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierRecord]: ...


@dataclass
class MemoryStorageTierRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierRecord]
    order: list[str]

    def find(self, code: str) -> StorageTierRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierRecord) -> None:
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

    def list(self) -> list[StorageTierRecord]:
        out: list[StorageTierRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_record_store() -> StorageTierRecordStore:
    return MemoryStorageTierRecordStore(items={}, order=[])


@dataclass
class CachedStorageTierRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierRecordStore
    entries: dict[str, StorageTierRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierRecord]:
        return self.inner.list()


def new_cached_storage_tier_record_store(
    inner: MemoryStorageTierRecordStore,
    ttl: int,
    clock: Clock,
) -> StorageTierRecordStore:
    return CachedStorageTierRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierRecordQuery:
    """Selects storage tier records. Empty fields match all."""

    category: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierRecord) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierRecord]) -> list[StorageTierRecord]:
        matched: list[StorageTierRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_records(
    store: StorageTierRecordStore,
    query: StorageTierRecordQuery,
) -> list[StorageTierRecord]:
    return query.apply(store.list())


class StorageTierRecordModifier(Protocol):
    """One step of the storage tier record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierRecord, value: float) -> float: ...


@dataclass
class PercentStorageTierRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStorageTierRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStorageTierRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStorageTierRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierRecordEngine:
    """Runs the storage tier record steps in order and keeps a trace of each."""

    steps: list[StorageTierRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierRecord) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_record_engine(flags: Registry) -> StorageTierRecordEngine:
    return StorageTierRecordEngine(
        steps=[PercentStorageTierRecordAdjuster(percent=-2.3), FlaggedStorageTierRecordAdjuster(flags=flags, flag="storage-tier-record-lenient", percent=-5.5), CapStorageTierRecordAdjuster(cap=3171.0), TieredStorageTierRecordAdjuster(bounds=[3910.0, 4325.0, 5070.0, 5402.0], rates=[0.84, 1.15, 1.09, 0.94])],
        trace=[],
        floor=1.5,
        ceiling=30122.3,
    )


@dataclass
class StorageTierRecordView:
    """How screens and exports show a storage tier record."""

    code: str
    name: str
    limit: str
    category_text: str
    column: str
    freshness_hours: str
    locale: str
    status_label: str


def to_storage_tier_record_view(item: StorageTierRecord) -> StorageTierRecordView:
    return StorageTierRecordView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 80),
        limit=str(item.limit),
        category_text=item.category,
        column=item.column,
        freshness_hours=str(item.freshness_hours),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_record_views(items: list[StorageTierRecord]) -> list[StorageTierRecordView]:
    views: list[StorageTierRecordView] = []
    for item in items:
        views.append(to_storage_tier_record_view(item))
    return views


def sum_storage_tier_record_view(view: StorageTierRecordView) -> float:
    parsed_limit = int(view.limit)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_limit) + float(parsed_freshness_hours)


def probe_storage_tier_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def storage_tier_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_storage_tier_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_storage_tier_notices_for_record(
    items: list[ScheduledStorageTierNotice],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_storage_tier_records_from_notice(items: list[ScheduledStorageTierNotice]) -> list[StorageTierRecord]:
    out: list[StorageTierRecord] = []
    for item in items:
        derived = new_storage_tier_record(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_storage_tier_record(item: StorageTierRecord) -> str:
    return storage_tier_checkpoint_bucket(item.effective_load())
