"""Legacy backfill manifests: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class LegacyBackfillManifestStatus(StrEnum):
    """Where a legacy backfill manifest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyBackfillManifest:
    """One legacy backfill manifest, with what the planners need to act on it."""

    code: str
    label: str
    schema_version: int
    summary: str
    retries: int
    status: LegacyBackfillManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBackfillManifestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyBackfillManifestStatus) -> bool:
        match self.status:
            case LegacyBackfillManifestStatus.IDLE:
                match next_:
                    case LegacyBackfillManifestStatus.WARMING:
                        return True
                return False
            case LegacyBackfillManifestStatus.WARMING:
                return next_ == LegacyBackfillManifestStatus.DRAINING
            case LegacyBackfillManifestStatus.READY:
                return next_ == LegacyBackfillManifestStatus.DRAINING or next_ == LegacyBackfillManifestStatus.STOPPED
            case LegacyBackfillManifestStatus.DRAINING:
                match next_:
                    case LegacyBackfillManifestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyBackfillManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy backfill manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'legacy backfill manifest'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.schema_version) + float(self.retries), 2)

    def copy(self) -> LegacyBackfillManifest:
        return LegacyBackfillManifest(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            summary=self.summary,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_backfill_manifest(code: str, label: str) -> LegacyBackfillManifest:
    """Starts a legacy backfill manifest in status idle."""
    return LegacyBackfillManifest(
        code=code,
        label=label,
        schema_version=0,
        summary="",
        retries=0,
        status=LegacyBackfillManifestStatus.IDLE,
    )


class LegacyBackfillManifestStore(Protocol):
    """Keeps legacy backfill manifests by code."""

    def find(self, code: str) -> LegacyBackfillManifest | None: ...

    def save(self, item: LegacyBackfillManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyBackfillManifest]: ...


@dataclass
class MemoryLegacyBackfillManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyBackfillManifest]
    order: list[str]

    def find(self, code: str) -> LegacyBackfillManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyBackfillManifest) -> None:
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

    def list(self) -> list[LegacyBackfillManifest]:
        out: list[LegacyBackfillManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_backfill_manifest_store() -> LegacyBackfillManifestStore:
    return MemoryLegacyBackfillManifestStore(items={}, order=[])


@dataclass
class CachedLegacyBackfillManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyBackfillManifestStore
    entries: dict[str, LegacyBackfillManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyBackfillManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyBackfillManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyBackfillManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyBackfillManifest]:
        return self.inner.list()


def new_cached_legacy_backfill_manifest_store(
    inner: MemoryLegacyBackfillManifestStore,
    ttl: int,
    clock: Clock,
) -> LegacyBackfillManifestStore:
    return CachedLegacyBackfillManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyBackfillManifestQuery:
    """Selects legacy backfill manifests. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyBackfillManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyBackfillManifest]) -> list[LegacyBackfillManifest]:
        matched: list[LegacyBackfillManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_backfill_manifests(
    store: LegacyBackfillManifestStore,
    query: LegacyBackfillManifestQuery,
) -> list[LegacyBackfillManifest]:
    return query.apply(store.list())


@dataclass
class LegacyBackfillManifestView:
    """How screens and exports show a legacy backfill manifest."""

    code: str
    label: str
    schema_version: str
    summary: str
    retries: str
    status_label: str


def to_legacy_backfill_manifest_view(item: LegacyBackfillManifest) -> LegacyBackfillManifestView:
    return LegacyBackfillManifestView(
        code=truncate(item.code, 80),
        label=item.label,
        schema_version=str(item.schema_version),
        summary=item.summary,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_backfill_manifest_views(items: list[LegacyBackfillManifest]) -> list[LegacyBackfillManifestView]:
    views: list[LegacyBackfillManifestView] = []
    for item in items:
        views.append(to_legacy_backfill_manifest_view(item))
    return views


def sum_legacy_backfill_manifest_view(view: LegacyBackfillManifestView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_retries = int(view.retries)
    return float(parsed_schema_version) + float(parsed_retries)


def merge_legacy_backfill_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_legacy_backfill_manifest_code(code: str) -> str:
    """Puts a legacy backfill manifest code in its canonical LBM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LBM-"):
        return clean
    return f"LBM-{clean.replace(' ', '-')}"
