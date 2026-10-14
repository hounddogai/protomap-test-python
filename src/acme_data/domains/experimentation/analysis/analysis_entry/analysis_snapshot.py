"""Analysis snapshots: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AnalysisSnapshotStatus(StrEnum):
    """Where a analysis snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AnalysisSnapshot:
    """The record of a analysis snapshot and its current status."""

    code: str
    title: str
    source: str
    limit: int
    sequence: int
    status: AnalysisSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AnalysisSnapshotStatus) -> bool:
        match self.status:
            case AnalysisSnapshotStatus.IDLE:
                return next_ == AnalysisSnapshotStatus.DRAINING
            case AnalysisSnapshotStatus.WARMING:
                match next_:
                    case AnalysisSnapshotStatus.DRAINING:
                        return True
                return False
            case AnalysisSnapshotStatus.READY:
                match next_:
                    case AnalysisSnapshotStatus.STOPPED:
                        return True
                return False
            case AnalysisSnapshotStatus.DRAINING:
                return next_ == AnalysisSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: AnalysisSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.sequence) + float(self.limit), 2)

    def copy(self) -> AnalysisSnapshot:
        return AnalysisSnapshot(
            code=self.code,
            title=self.title,
            source=self.source,
            limit=self.limit,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_analysis_snapshot(code: str, title: str) -> AnalysisSnapshot:
    """Starts a analysis snapshot in status idle."""
    return AnalysisSnapshot(
        code=code,
        title=title,
        source="",
        limit=0,
        sequence=0,
        status=AnalysisSnapshotStatus.IDLE,
    )


class AnalysisSnapshotStore(Protocol):
    """Keeps analysis snapshots by code."""

    def find(self, code: str) -> AnalysisSnapshot | None: ...

    def save(self, item: AnalysisSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisSnapshot]: ...


@dataclass
class MemoryAnalysisSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisSnapshot]
    order: list[str]

    def find(self, code: str) -> AnalysisSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisSnapshot) -> None:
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

    def list(self) -> list[AnalysisSnapshot]:
        out: list[AnalysisSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_snapshot_store() -> AnalysisSnapshotStore:
    return MemoryAnalysisSnapshotStore(items={}, order=[])


@dataclass
class CachedAnalysisSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisSnapshotStore
    entries: dict[str, AnalysisSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisSnapshot]:
        return self.inner.list()


def new_cached_analysis_snapshot_store(
    inner: MemoryAnalysisSnapshotStore,
    ttl: int,
    clock: Clock,
) -> AnalysisSnapshotStore:
    return CachedAnalysisSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisSnapshotQuery:
    """Selects analysis snapshots. Empty fields match all."""

    source: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisSnapshot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisSnapshot]) -> list[AnalysisSnapshot]:
        matched: list[AnalysisSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_snapshots(store: AnalysisSnapshotStore, query: AnalysisSnapshotQuery) -> list[AnalysisSnapshot]:
    return query.apply(store.list())


def analysis_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_analysis_snapshot(score: float) -> str:
    """Names the band a analysis snapshot score falls in."""
    if score < 5.5:
        return "medium"
    if score < 90.6:
        return "critical"
    return "high"
