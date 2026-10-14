"""Scheduled consent snapshots: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledConsentSnapshotStatus(StrEnum):
    """Where a scheduled consent snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledConsentSnapshot:
    """One scheduled consent snapshot, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    ratio: float
    revision: int
    capacity: int
    threshold: float
    status: ScheduledConsentSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledConsentSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledConsentSnapshotStatus) -> bool:
        match self.status:
            case ScheduledConsentSnapshotStatus.PROPOSED:
                return next_ == ScheduledConsentSnapshotStatus.REJECTED
            case ScheduledConsentSnapshotStatus.APPROVED:
                return next_ == ScheduledConsentSnapshotStatus.REJECTED or next_ == ScheduledConsentSnapshotStatus.WITHDRAWN
            case ScheduledConsentSnapshotStatus.REJECTED:
                return next_ == ScheduledConsentSnapshotStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledConsentSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled consent snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(self.threshold * float(self.limit), 2)

    def copy(self) -> ScheduledConsentSnapshot:
        return ScheduledConsentSnapshot(
            code=self.code,
            name=self.name,
            limit=self.limit,
            ratio=self.ratio,
            revision=self.revision,
            capacity=self.capacity,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_consent_snapshot(code: str, name: str) -> ScheduledConsentSnapshot:
    """Starts a scheduled consent snapshot in status proposed."""
    return ScheduledConsentSnapshot(
        code=code,
        name=name,
        limit=0,
        ratio=0.0,
        revision=0,
        capacity=0,
        threshold=0.0,
        status=ScheduledConsentSnapshotStatus.PROPOSED,
    )


class ScheduledConsentSnapshotStore(Protocol):
    """Keeps scheduled consent snapshots by code."""

    def find(self, code: str) -> ScheduledConsentSnapshot | None: ...

    def save(self, item: ScheduledConsentSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledConsentSnapshot]: ...


@dataclass
class MemoryScheduledConsentSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledConsentSnapshot]
    order: list[str]

    def find(self, code: str) -> ScheduledConsentSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledConsentSnapshot) -> None:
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

    def list(self) -> list[ScheduledConsentSnapshot]:
        out: list[ScheduledConsentSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_consent_snapshot_store() -> ScheduledConsentSnapshotStore:
    return MemoryScheduledConsentSnapshotStore(items={}, order=[])


@dataclass
class CachedScheduledConsentSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledConsentSnapshotStore
    entries: dict[str, ScheduledConsentSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledConsentSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledConsentSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledConsentSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledConsentSnapshot]:
        return self.inner.list()


def new_cached_scheduled_consent_snapshot_store(
    inner: MemoryScheduledConsentSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledConsentSnapshotStore:
    return CachedScheduledConsentSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledConsentSnapshotQuery:
    """Selects scheduled consent snapshots. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledConsentSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledConsentSnapshot]) -> list[ScheduledConsentSnapshot]:
        matched: list[ScheduledConsentSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_consent_snapshots(
    store: ScheduledConsentSnapshotStore,
    query: ScheduledConsentSnapshotQuery,
) -> list[ScheduledConsentSnapshot]:
    return query.apply(store.list())


def scheduled_consent_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_scheduled_consent_snapshot(score: float) -> str:
    """Names the band a scheduled consent snapshot score falls in."""
    if score < 23.6:
        return "ok"
    if score < 36.0:
        return "critical"
    if score < 88.2:
        return "high"
    return "minimal"


def scheduled_consent_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
