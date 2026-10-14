"""Fallback certification manifests: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackCertificationManifestStatus(StrEnum):
    """Where a fallback certification manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackCertificationManifest:
    """A fallback certification manifest as the certification team keeps it."""

    code: str
    name: str
    bytes_scanned: int
    notes: str
    priority: int
    row_count: int
    status: FallbackCertificationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCertificationManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackCertificationManifestStatus) -> bool:
        match self.status:
            case FallbackCertificationManifestStatus.NEW:
                match next_:
                    case FallbackCertificationManifestStatus.FAILED:
                        return True
                return False
            case FallbackCertificationManifestStatus.QUEUED:
                return next_ == FallbackCertificationManifestStatus.RUNNING
            case FallbackCertificationManifestStatus.RUNNING:
                match next_:
                    case FallbackCertificationManifestStatus.DONE:
                        return True
                return False
            case FallbackCertificationManifestStatus.DONE:
                match next_:
                    case FallbackCertificationManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCertificationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback certification manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback certification manifest'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.row_count) - float(self.bytes_scanned), 2)

    def copy(self) -> FallbackCertificationManifest:
        return FallbackCertificationManifest(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            notes=self.notes,
            priority=self.priority,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_certification_manifest(code: str, name: str) -> FallbackCertificationManifest:
    """Starts a fallback certification manifest in status new."""
    return FallbackCertificationManifest(
        code=code,
        name=name,
        bytes_scanned=0,
        notes="",
        priority=0,
        row_count=0,
        status=FallbackCertificationManifestStatus.NEW,
    )


class FallbackCertificationManifestStore(Protocol):
    """Keeps fallback certification manifests by code."""

    def find(self, code: str) -> FallbackCertificationManifest | None: ...

    def save(self, item: FallbackCertificationManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCertificationManifest]: ...


@dataclass
class MemoryFallbackCertificationManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCertificationManifest]
    order: list[str]

    def find(self, code: str) -> FallbackCertificationManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCertificationManifest) -> None:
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

    def list(self) -> list[FallbackCertificationManifest]:
        out: list[FallbackCertificationManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_certification_manifest_store() -> FallbackCertificationManifestStore:
    return MemoryFallbackCertificationManifestStore(items={}, order=[])


@dataclass
class CachedFallbackCertificationManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCertificationManifestStore
    entries: dict[str, FallbackCertificationManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCertificationManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCertificationManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCertificationManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCertificationManifest]:
        return self.inner.list()


def new_cached_fallback_certification_manifest_store(
    inner: MemoryFallbackCertificationManifestStore,
    ttl: int,
    clock: Clock,
) -> FallbackCertificationManifestStore:
    return CachedFallbackCertificationManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCertificationManifestQuery:
    """Selects fallback certification manifests. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCertificationManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCertificationManifest]) -> list[FallbackCertificationManifest]:
        matched: list[FallbackCertificationManifest] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_certification_manifests(
    store: FallbackCertificationManifestStore,
    query: FallbackCertificationManifestQuery,
) -> list[FallbackCertificationManifest]:
    return query.apply(store.list())


@dataclass
class FallbackCertificationManifestView:
    """How screens and exports show a fallback certification manifest."""

    code: str
    name: str
    bytes_scanned: str
    notes_text: str
    priority: str
    row_count: str
    status_label: str


def to_fallback_certification_manifest_view(
    item: FallbackCertificationManifest,
) -> FallbackCertificationManifestView:
    return FallbackCertificationManifestView(
        code=item.code,
        name=item.name,
        bytes_scanned=str(item.bytes_scanned),
        notes_text=item.notes,
        priority=str(item.priority),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_certification_manifest_views(
    items: list[FallbackCertificationManifest],
) -> list[FallbackCertificationManifestView]:
    views: list[FallbackCertificationManifestView] = []
    for item in items:
        views.append(to_fallback_certification_manifest_view(item))
    return views


def sum_fallback_certification_manifest_view(view: FallbackCertificationManifestView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_priority = int(view.priority)
    parsed_row_count = int(view.row_count)
    return float(parsed_bytes_scanned) + float(parsed_priority) + float(parsed_row_count)


def fallback_certification_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89224.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89224.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_fallback_certification_manifest(score: float) -> str:
    """Names the band a fallback certification manifest score falls in."""
    if score < 5.6:
        return "elevated"
    if score < 90.9:
        return "ok"
    return "critical"


def fallback_certification_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
