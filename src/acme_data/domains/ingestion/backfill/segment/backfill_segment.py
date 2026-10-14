"""Backfill segments: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_audit.legacy_connector_audit import LegacyConnectorAudit
from acme_data.domains.ingestion.connector.connector_audit.lenient_connector_variance import (
    lenient_connector_variance_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BackfillSegmentStatus(StrEnum):
    """Where a backfill segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BackfillSegment:
    """A backfill segment as the backfill team keeps it."""

    code: str
    name: str
    capacity: int
    feature_name: str
    archived: bool
    version: int
    bytes_scanned: int
    schema_version: int
    retries: int
    contact_email: str
    null_ratio: float
    status: BackfillSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BackfillSegmentStatus) -> bool:
        match self.status:
            case BackfillSegmentStatus.OPEN:
                return next_ == BackfillSegmentStatus.REOPENED or next_ == BackfillSegmentStatus.ARCHIVED
            case BackfillSegmentStatus.IN_REVIEW:
                match next_:
                    case BackfillSegmentStatus.RESOLVED | BackfillSegmentStatus.REOPENED:
                        return True
                return False
            case BackfillSegmentStatus.RESOLVED:
                match next_:
                    case BackfillSegmentStatus.REOPENED | BackfillSegmentStatus.ARCHIVED:
                        return True
                return False
            case BackfillSegmentStatus.REOPENED:
                match next_:
                    case BackfillSegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_volume(self) -> float:
        return round(float(self.retries) + self.null_ratio, 2)

    def copy(self) -> BackfillSegment:
        return BackfillSegment(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            feature_name=self.feature_name,
            archived=self.archived,
            version=self.version,
            bytes_scanned=self.bytes_scanned,
            schema_version=self.schema_version,
            retries=self.retries,
            contact_email=self.contact_email,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_backfill_segment(code: str, name: str) -> BackfillSegment:
    """Starts a backfill segment in status open."""
    return BackfillSegment(
        code=code,
        name=name,
        capacity=0,
        feature_name="",
        archived=False,
        version=0,
        bytes_scanned=0,
        schema_version=0,
        retries=0,
        contact_email="",
        null_ratio=0.0,
        status=BackfillSegmentStatus.OPEN,
    )


class BackfillSegmentStore(Protocol):
    """Keeps backfill segments by code."""

    def find(self, code: str) -> BackfillSegment | None: ...

    def save(self, item: BackfillSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillSegment]: ...


@dataclass
class MemoryBackfillSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillSegment]
    order: list[str]

    def find(self, code: str) -> BackfillSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillSegment) -> None:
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

    def list(self) -> list[BackfillSegment]:
        out: list[BackfillSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_segment_store() -> BackfillSegmentStore:
    return MemoryBackfillSegmentStore(items={}, order=[])


@dataclass
class CachedBackfillSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillSegmentStore
    entries: dict[str, BackfillSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillSegment]:
        return self.inner.list()


def new_cached_backfill_segment_store(
    inner: MemoryBackfillSegmentStore,
    ttl: int,
    clock: Clock,
) -> BackfillSegmentStore:
    return CachedBackfillSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillSegmentQuery:
    """Selects backfill segments. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillSegment]) -> list[BackfillSegment]:
        matched: list[BackfillSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_segments(store: BackfillSegmentStore, query: BackfillSegmentQuery) -> list[BackfillSegment]:
    return query.apply(store.list())


def backfill_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90105.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90105.0:
            break
        spent += amount
        accepted += 1
    return accepted


def backfill_segment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def backfill_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_legacy_connector_audits_for_segment(items: list[LegacyConnectorAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_backfill_segments_from_audit(items: list[LegacyConnectorAudit]) -> list[BackfillSegment]:
    out: list[BackfillSegment] = []
    for item in items:
        derived = new_backfill_segment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_backfill_segment(item: BackfillSegment) -> str:
    return lenient_connector_variance_bucket(item.weighted_volume())
