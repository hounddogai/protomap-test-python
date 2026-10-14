"""Pending feature view records: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class PendingFeatureViewRecordStatus(StrEnum):
    """Where a pending feature view record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingFeatureViewRecord:
    """The record of a pending feature view record and its current status."""

    code: str
    name: str
    amount: float
    reviewer: str
    active: bool
    timezone: str
    unit: str
    visible: bool
    status: PendingFeatureViewRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingFeatureViewRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingFeatureViewRecordStatus) -> bool:
        match self.status:
            case PendingFeatureViewRecordStatus.PLANNED:
                return next_ == PendingFeatureViewRecordStatus.COMPLETED
            case PendingFeatureViewRecordStatus.SCHEDULED:
                match next_:
                    case PendingFeatureViewRecordStatus.COMPLETED | PendingFeatureViewRecordStatus.CANCELLED:
                        return True
                return False
            case PendingFeatureViewRecordStatus.IN_PROGRESS:
                match next_:
                    case PendingFeatureViewRecordStatus.COMPLETED:
                        return True
                return False
            case PendingFeatureViewRecordStatus.COMPLETED:
                match next_:
                    case PendingFeatureViewRecordStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingFeatureViewRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending feature view record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending feature view record'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> PendingFeatureViewRecord:
        return PendingFeatureViewRecord(
            code=self.code,
            name=self.name,
            amount=self.amount,
            reviewer=self.reviewer,
            active=self.active,
            timezone=self.timezone,
            unit=self.unit,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_feature_view_record(code: str, name: str) -> PendingFeatureViewRecord:
    """Starts a pending feature view record in status planned."""
    return PendingFeatureViewRecord(
        code=code,
        name=name,
        amount=0.0,
        reviewer="",
        active=False,
        timezone="",
        unit="",
        visible=False,
        status=PendingFeatureViewRecordStatus.PLANNED,
    )


class PendingFeatureViewRecordStore(Protocol):
    """Keeps pending feature view records by code."""

    def find(self, code: str) -> PendingFeatureViewRecord | None: ...

    def save(self, item: PendingFeatureViewRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingFeatureViewRecord]: ...


@dataclass
class MemoryPendingFeatureViewRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingFeatureViewRecord]
    order: list[str]

    def find(self, code: str) -> PendingFeatureViewRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingFeatureViewRecord) -> None:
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

    def list(self) -> list[PendingFeatureViewRecord]:
        out: list[PendingFeatureViewRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_feature_view_record_store() -> PendingFeatureViewRecordStore:
    return MemoryPendingFeatureViewRecordStore(items={}, order=[])


@dataclass
class CachedPendingFeatureViewRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingFeatureViewRecordStore
    entries: dict[str, PendingFeatureViewRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingFeatureViewRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingFeatureViewRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingFeatureViewRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingFeatureViewRecord]:
        return self.inner.list()


def new_cached_pending_feature_view_record_store(
    inner: MemoryPendingFeatureViewRecordStore,
    ttl: int,
    clock: Clock,
) -> PendingFeatureViewRecordStore:
    return CachedPendingFeatureViewRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingFeatureViewRecordQuery:
    """Selects pending feature view records. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingFeatureViewRecord) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingFeatureViewRecord]) -> list[PendingFeatureViewRecord]:
        matched: list[PendingFeatureViewRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_feature_view_records(
    store: PendingFeatureViewRecordStore,
    query: PendingFeatureViewRecordQuery,
) -> list[PendingFeatureViewRecord]:
    return query.apply(store.list())


def classify_pending_feature_view_record(score: float) -> str:
    """Names the band a pending feature view record score falls in."""
    if score < 35.7:
        return "medium"
    if score < 39.9:
        return "minimal"
    if score < 70.4:
        return "ok"
    if score < 91.9:
        return "low"
    return "critical"


def merge_pending_feature_view_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_feature_view_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
