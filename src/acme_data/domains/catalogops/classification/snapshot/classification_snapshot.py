"""Classification snapshots: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.baseline.batched_domain_baseline import (
    normalize_batched_domain_baseline_code,
)
from acme_data.domains.catalogops.domain.baseline.regional_domain_baseline import RegionalDomainBaseline
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ClassificationSnapshotStatus(StrEnum):
    """Where a classification snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ClassificationSnapshot:
    """The record of a classification snapshot and its current status."""

    code: str
    title: str
    job_id: str
    phone: str
    duration_minutes: int
    batch_size: int
    summary: str
    maximum: float
    created_at: int
    status: ClassificationSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ClassificationSnapshotStatus) -> bool:
        match self.status:
            case ClassificationSnapshotStatus.NEW:
                return next_ == ClassificationSnapshotStatus.FAILED
            case ClassificationSnapshotStatus.QUEUED:
                return next_ == ClassificationSnapshotStatus.DONE or next_ == ClassificationSnapshotStatus.FAILED
            case ClassificationSnapshotStatus.RUNNING:
                match next_:
                    case ClassificationSnapshotStatus.FAILED:
                        return True
                return False
            case ClassificationSnapshotStatus.DONE:
                match next_:
                    case ClassificationSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) * float(self.duration_minutes), 2)

    def copy(self) -> ClassificationSnapshot:
        return ClassificationSnapshot(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            phone=self.phone,
            duration_minutes=self.duration_minutes,
            batch_size=self.batch_size,
            summary=self.summary,
            maximum=self.maximum,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_snapshot(code: str, title: str) -> ClassificationSnapshot:
    """Starts a classification snapshot in status new."""
    return ClassificationSnapshot(
        code=code,
        title=title,
        job_id="",
        phone="",
        duration_minutes=0,
        batch_size=0,
        summary="",
        maximum=0.0,
        created_at=0,
        status=ClassificationSnapshotStatus.NEW,
    )


class ClassificationSnapshotStore(Protocol):
    """Keeps classification snapshots by code."""

    def find(self, code: str) -> ClassificationSnapshot | None: ...

    def save(self, item: ClassificationSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationSnapshot]: ...


@dataclass
class MemoryClassificationSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationSnapshot]
    order: list[str]

    def find(self, code: str) -> ClassificationSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationSnapshot) -> None:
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

    def list(self) -> list[ClassificationSnapshot]:
        out: list[ClassificationSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_snapshot_store() -> ClassificationSnapshotStore:
    return MemoryClassificationSnapshotStore(items={}, order=[])


@dataclass
class CachedClassificationSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationSnapshotStore
    entries: dict[str, ClassificationSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationSnapshot]:
        return self.inner.list()


def new_cached_classification_snapshot_store(
    inner: MemoryClassificationSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ClassificationSnapshotStore:
    return CachedClassificationSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationSnapshotQuery:
    """Selects classification snapshots. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationSnapshot]) -> list[ClassificationSnapshot]:
        matched: list[ClassificationSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_snapshots(
    store: ClassificationSnapshotStore,
    query: ClassificationSnapshotQuery,
) -> list[ClassificationSnapshot]:
    return query.apply(store.list())


def classification_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classification_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_regional_domain_baselines_for_snapshot(items: list[RegionalDomainBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_classification_snapshots_from_baseline(
    items: list[RegionalDomainBaseline],
) -> list[ClassificationSnapshot]:
    out: list[ClassificationSnapshot] = []
    for item in items:
        derived = new_classification_snapshot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_classification_snapshot(item: ClassificationSnapshot) -> str:
    return normalize_batched_domain_baseline_code(item.code)
