"""Batched sync run entries: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class BatchedSyncRunEntryStatus(StrEnum):
    """Where a batched sync run entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedSyncRunEntry:
    """The record of a batched sync run entry and its current status."""

    code: str
    name: str
    segment: str
    active: bool
    owner_id: str
    grace_days: int
    status: BatchedSyncRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSyncRunEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedSyncRunEntryStatus) -> bool:
        match self.status:
            case BatchedSyncRunEntryStatus.REQUESTED:
                return next_ == BatchedSyncRunEntryStatus.GRANTED or next_ == BatchedSyncRunEntryStatus.EXPIRED
            case BatchedSyncRunEntryStatus.GRANTED:
                match next_:
                    case BatchedSyncRunEntryStatus.REVOKED | BatchedSyncRunEntryStatus.EXPIRED:
                        return True
                return False
            case BatchedSyncRunEntryStatus.REVOKED:
                match next_:
                    case BatchedSyncRunEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedSyncRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched sync run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> BatchedSyncRunEntry:
        return BatchedSyncRunEntry(
            code=self.code,
            name=self.name,
            segment=self.segment,
            active=self.active,
            owner_id=self.owner_id,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_sync_run_entry(code: str, name: str) -> BatchedSyncRunEntry:
    """Starts a batched sync run entry in status requested."""
    return BatchedSyncRunEntry(
        code=code,
        name=name,
        segment="",
        active=False,
        owner_id="",
        grace_days=0,
        status=BatchedSyncRunEntryStatus.REQUESTED,
    )


class BatchedSyncRunEntryStore(Protocol):
    """Keeps batched sync run entries by code."""

    def find(self, code: str) -> BatchedSyncRunEntry | None: ...

    def save(self, item: BatchedSyncRunEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedSyncRunEntry]: ...


@dataclass
class MemoryBatchedSyncRunEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedSyncRunEntry]
    order: list[str]

    def find(self, code: str) -> BatchedSyncRunEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedSyncRunEntry) -> None:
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

    def list(self) -> list[BatchedSyncRunEntry]:
        out: list[BatchedSyncRunEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_sync_run_entry_store() -> BatchedSyncRunEntryStore:
    return MemoryBatchedSyncRunEntryStore(items={}, order=[])


@dataclass
class CachedBatchedSyncRunEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedSyncRunEntryStore
    entries: dict[str, BatchedSyncRunEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedSyncRunEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedSyncRunEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedSyncRunEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedSyncRunEntry]:
        return self.inner.list()


def new_cached_batched_sync_run_entry_store(
    inner: MemoryBatchedSyncRunEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedSyncRunEntryStore:
    return CachedBatchedSyncRunEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedSyncRunEntryQuery:
    """Selects batched sync run entries. Empty fields match all."""

    segment: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedSyncRunEntry) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedSyncRunEntry]) -> list[BatchedSyncRunEntry]:
        matched: list[BatchedSyncRunEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_sync_run_entries(
    store: BatchedSyncRunEntryStore,
    query: BatchedSyncRunEntryQuery,
) -> list[BatchedSyncRunEntry]:
    return query.apply(store.list())


def normalize_batched_sync_run_entry_code(code: str) -> str:
    """Puts a batched sync run entry code in its canonical BSRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BSRE-"):
        return clean
    return f"BSRE-{clean.replace(' ', '-')}"


def classify_batched_sync_run_entry(score: float) -> str:
    """Names the band a batched sync run entry score falls in."""
    if score < 42.0:
        return "ok"
    if score < 75.0:
        return "high"
    if score < 93.7:
        return "elevated"
    return "watch"
