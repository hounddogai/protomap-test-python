"""Batched certification records: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedCertificationRecordStatus(StrEnum):
    """Where a batched certification record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedCertificationRecord:
    """A batched certification record. Its code is unique within a tenant."""

    code: str
    label: str
    updated_at: int
    score: float
    sequence: int
    country: str
    checksum: str
    region: str
    status: BatchedCertificationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCertificationRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedCertificationRecordStatus) -> bool:
        match self.status:
            case BatchedCertificationRecordStatus.PLANNED:
                return next_ == BatchedCertificationRecordStatus.IN_PROGRESS
            case BatchedCertificationRecordStatus.SCHEDULED:
                match next_:
                    case BatchedCertificationRecordStatus.COMPLETED | BatchedCertificationRecordStatus.CANCELLED:
                        return True
                return False
            case BatchedCertificationRecordStatus.IN_PROGRESS:
                match next_:
                    case BatchedCertificationRecordStatus.COMPLETED:
                        return True
                return False
            case BatchedCertificationRecordStatus.COMPLETED:
                return next_ == BatchedCertificationRecordStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedCertificationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched certification record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(self.score - float(self.updated_at), 2)

    def copy(self) -> BatchedCertificationRecord:
        return BatchedCertificationRecord(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            score=self.score,
            sequence=self.sequence,
            country=self.country,
            checksum=self.checksum,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_certification_record(code: str, label: str) -> BatchedCertificationRecord:
    """Starts a batched certification record in status planned."""
    return BatchedCertificationRecord(
        code=code,
        label=label,
        updated_at=0,
        score=0.0,
        sequence=0,
        country="",
        checksum="",
        region="",
        status=BatchedCertificationRecordStatus.PLANNED,
    )


class BatchedCertificationRecordStore(Protocol):
    """Keeps batched certification records by code."""

    def find(self, code: str) -> BatchedCertificationRecord | None: ...

    def save(self, item: BatchedCertificationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCertificationRecord]: ...


@dataclass
class MemoryBatchedCertificationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCertificationRecord]
    order: list[str]

    def find(self, code: str) -> BatchedCertificationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCertificationRecord) -> None:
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

    def list(self) -> list[BatchedCertificationRecord]:
        out: list[BatchedCertificationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_certification_record_store() -> BatchedCertificationRecordStore:
    return MemoryBatchedCertificationRecordStore(items={}, order=[])


@dataclass
class CachedBatchedCertificationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCertificationRecordStore
    entries: dict[str, BatchedCertificationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCertificationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCertificationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCertificationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCertificationRecord]:
        return self.inner.list()


def new_cached_batched_certification_record_store(
    inner: MemoryBatchedCertificationRecordStore,
    ttl: int,
    clock: Clock,
) -> BatchedCertificationRecordStore:
    return CachedBatchedCertificationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCertificationRecordQuery:
    """Selects batched certification records. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCertificationRecord) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCertificationRecord]) -> list[BatchedCertificationRecord]:
        matched: list[BatchedCertificationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_certification_records(
    store: BatchedCertificationRecordStore,
    query: BatchedCertificationRecordQuery,
) -> list[BatchedCertificationRecord]:
    return query.apply(store.list())


@dataclass
class BatchedCertificationRecordView:
    """How screens and exports show a batched certification record."""

    code: str
    label: str
    updated_at_text: str
    score: str
    sequence: str
    country_text: str
    checksum_text: str
    region: str
    status_label: str


def to_batched_certification_record_view(item: BatchedCertificationRecord) -> BatchedCertificationRecordView:
    return BatchedCertificationRecordView(
        code=truncate(item.code, 80),
        label=item.label,
        updated_at_text=str(item.updated_at),
        score=format(item.score, ".2f"),
        sequence=str(item.sequence),
        country_text=truncate(item.country, 80),
        checksum_text=item.checksum,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_batched_certification_record_views(
    items: list[BatchedCertificationRecord],
) -> list[BatchedCertificationRecordView]:
    views: list[BatchedCertificationRecordView] = []
    for item in items:
        views.append(to_batched_certification_record_view(item))
    return views


def sum_batched_certification_record_view(view: BatchedCertificationRecordView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_score = float(view.score)
    parsed_sequence = int(view.sequence)
    return float(parsed_updated_at) + parsed_score + float(parsed_sequence)


def probe_batched_certification_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-certification-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_certification_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_certification_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
