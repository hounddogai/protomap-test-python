"""Snapshot preferences: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SnapshotPreferenceStatus(StrEnum):
    """Where a snapshot preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SnapshotPreference:
    """A snapshot preference. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    segment: str
    row_count: int
    visible: bool
    weight: float
    status: SnapshotPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SnapshotPreferenceStatus) -> bool:
        match self.status:
            case SnapshotPreferenceStatus.OPEN:
                return next_ == SnapshotPreferenceStatus.IN_REVIEW or next_ == SnapshotPreferenceStatus.REOPENED
            case SnapshotPreferenceStatus.IN_REVIEW:
                return next_ == SnapshotPreferenceStatus.ARCHIVED
            case SnapshotPreferenceStatus.RESOLVED:
                return next_ == SnapshotPreferenceStatus.REOPENED
            case SnapshotPreferenceStatus.REOPENED:
                return next_ == SnapshotPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: SnapshotPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(self.weight - float(self.row_count), 2)

    def copy(self) -> SnapshotPreference:
        return SnapshotPreference(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            segment=self.segment,
            row_count=self.row_count,
            visible=self.visible,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_snapshot_preference(code: str, label: str) -> SnapshotPreference:
    """Starts a snapshot preference in status open."""
    return SnapshotPreference(
        code=code,
        label=label,
        sequence=0,
        segment="",
        row_count=0,
        visible=False,
        weight=0.0,
        status=SnapshotPreferenceStatus.OPEN,
    )


class SnapshotPreferenceStore(Protocol):
    """Keeps snapshot preferences by code."""

    def find(self, code: str) -> SnapshotPreference | None: ...

    def save(self, item: SnapshotPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotPreference]: ...


@dataclass
class MemorySnapshotPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotPreference]
    order: list[str]

    def find(self, code: str) -> SnapshotPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotPreference) -> None:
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

    def list(self) -> list[SnapshotPreference]:
        out: list[SnapshotPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_preference_store() -> SnapshotPreferenceStore:
    return MemorySnapshotPreferenceStore(items={}, order=[])


@dataclass
class CachedSnapshotPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotPreferenceStore
    entries: dict[str, SnapshotPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotPreference]:
        return self.inner.list()


def new_cached_snapshot_preference_store(
    inner: MemorySnapshotPreferenceStore,
    ttl: int,
    clock: Clock,
) -> SnapshotPreferenceStore:
    return CachedSnapshotPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SnapshotPreferenceQuery:
    """Selects snapshot preferences. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotPreference) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotPreference]) -> list[SnapshotPreference]:
        matched: list[SnapshotPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_preferences(
    store: SnapshotPreferenceStore,
    query: SnapshotPreferenceQuery,
) -> list[SnapshotPreference]:
    return query.apply(store.list())


def normalize_snapshot_preference_code(code: str) -> str:
    """Puts a snapshot preference code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def snapshot_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
