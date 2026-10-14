"""Batched throttle snapshots: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedThrottleSnapshotStatus(StrEnum):
    """Where a batched throttle snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedThrottleSnapshot:
    """A batched throttle snapshot. Its code is unique within a tenant."""

    code: str
    label: str
    duration_minutes: int
    archived: bool
    expires_at: int
    null_ratio: float
    job_id: str
    summary: str
    status: BatchedThrottleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedThrottleSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedThrottleSnapshotStatus) -> bool:
        match self.status:
            case BatchedThrottleSnapshotStatus.PROPOSED:
                match next_:
                    case BatchedThrottleSnapshotStatus.APPROVED | BatchedThrottleSnapshotStatus.REJECTED:
                        return True
                return False
            case BatchedThrottleSnapshotStatus.APPROVED:
                return next_ == BatchedThrottleSnapshotStatus.WITHDRAWN
            case BatchedThrottleSnapshotStatus.REJECTED:
                match next_:
                    case BatchedThrottleSnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedThrottleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched throttle snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.expires_at) - self.null_ratio, 2)

    def copy(self) -> BatchedThrottleSnapshot:
        return BatchedThrottleSnapshot(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            archived=self.archived,
            expires_at=self.expires_at,
            null_ratio=self.null_ratio,
            job_id=self.job_id,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_throttle_snapshot(code: str, label: str) -> BatchedThrottleSnapshot:
    """Starts a batched throttle snapshot in status proposed."""
    return BatchedThrottleSnapshot(
        code=code,
        label=label,
        duration_minutes=0,
        archived=False,
        expires_at=0,
        null_ratio=0.0,
        job_id="",
        summary="",
        status=BatchedThrottleSnapshotStatus.PROPOSED,
    )


class BatchedThrottleSnapshotStore(Protocol):
    """Keeps batched throttle snapshots by code."""

    def find(self, code: str) -> BatchedThrottleSnapshot | None: ...

    def save(self, item: BatchedThrottleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedThrottleSnapshot]: ...


@dataclass
class MemoryBatchedThrottleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedThrottleSnapshot]
    order: list[str]

    def find(self, code: str) -> BatchedThrottleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedThrottleSnapshot) -> None:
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

    def list(self) -> list[BatchedThrottleSnapshot]:
        out: list[BatchedThrottleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_throttle_snapshot_store() -> BatchedThrottleSnapshotStore:
    return MemoryBatchedThrottleSnapshotStore(items={}, order=[])


@dataclass
class CachedBatchedThrottleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedThrottleSnapshotStore
    entries: dict[str, BatchedThrottleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedThrottleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedThrottleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedThrottleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedThrottleSnapshot]:
        return self.inner.list()


def new_cached_batched_throttle_snapshot_store(
    inner: MemoryBatchedThrottleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> BatchedThrottleSnapshotStore:
    return CachedBatchedThrottleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedThrottleSnapshotQuery:
    """Selects batched throttle snapshots. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedThrottleSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedThrottleSnapshot]) -> list[BatchedThrottleSnapshot]:
        matched: list[BatchedThrottleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_throttle_snapshots(
    store: BatchedThrottleSnapshotStore,
    query: BatchedThrottleSnapshotQuery,
) -> list[BatchedThrottleSnapshot]:
    return query.apply(store.list())


def normalize_batched_throttle_snapshot_code(code: str) -> str:
    """Puts a batched throttle snapshot code in its canonical BTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BTS-"):
        return clean
    return f"BTS-{clean.replace(' ', '-')}"


def classify_batched_throttle_snapshot(score: float) -> str:
    """Names the band a batched throttle snapshot score falls in."""
    if score < 71.9:
        return "watch"
    if score < 72.5:
        return "high"
    return "minimal"


def probe_batched_throttle_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-throttle-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
