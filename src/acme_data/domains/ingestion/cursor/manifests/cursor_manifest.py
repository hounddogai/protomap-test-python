"""Cursor manifests: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CursorManifestStatus(StrEnum):
    """Where a cursor manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CursorManifest:
    """A cursor manifest as the cursor team keeps it."""

    code: str
    label: str
    capacity: int
    bytes_scanned: int
    archived: bool
    sample_rate: float
    locale: str
    quantity: int
    phone: str
    status: CursorManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CursorManifestStatus) -> bool:
        match self.status:
            case CursorManifestStatus.DRAFT:
                return next_ == CursorManifestStatus.PENDING or next_ == CursorManifestStatus.ACTIVE
            case CursorManifestStatus.PENDING:
                match next_:
                    case CursorManifestStatus.ACTIVE | CursorManifestStatus.SUSPENDED:
                        return True
                return False
            case CursorManifestStatus.ACTIVE:
                return next_ == CursorManifestStatus.CLOSED
            case CursorManifestStatus.SUSPENDED:
                return next_ == CursorManifestStatus.CLOSED
        return False

    def move_to(self, next_: CursorManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(float(self.quantity) - float(self.capacity), 2)

    def copy(self) -> CursorManifest:
        return CursorManifest(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            bytes_scanned=self.bytes_scanned,
            archived=self.archived,
            sample_rate=self.sample_rate,
            locale=self.locale,
            quantity=self.quantity,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_cursor_manifest(code: str, label: str) -> CursorManifest:
    """Starts a cursor manifest in status draft."""
    return CursorManifest(
        code=code,
        label=label,
        capacity=0,
        bytes_scanned=0,
        archived=False,
        sample_rate=0.0,
        locale="",
        quantity=0,
        phone="",
        status=CursorManifestStatus.DRAFT,
    )


class CursorManifestStore(Protocol):
    """Keeps cursor manifests by code."""

    def find(self, code: str) -> CursorManifest | None: ...

    def save(self, item: CursorManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorManifest]: ...


@dataclass
class MemoryCursorManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorManifest]
    order: list[str]

    def find(self, code: str) -> CursorManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorManifest) -> None:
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

    def list(self) -> list[CursorManifest]:
        out: list[CursorManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_manifest_store() -> CursorManifestStore:
    return MemoryCursorManifestStore(items={}, order=[])


@dataclass
class CachedCursorManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorManifestStore
    entries: dict[str, CursorManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorManifest]:
        return self.inner.list()


def new_cached_cursor_manifest_store(
    inner: MemoryCursorManifestStore,
    ttl: int,
    clock: Clock,
) -> CursorManifestStore:
    return CachedCursorManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorManifestQuery:
    """Selects cursor manifests. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorManifest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorManifest]) -> list[CursorManifest]:
        matched: list[CursorManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_manifests(store: CursorManifestStore, query: CursorManifestQuery) -> list[CursorManifest]:
    return query.apply(store.list())


@dataclass
class CursorManifestView:
    """How screens and exports show a cursor manifest."""

    code: str
    label: str
    capacity: str
    bytes_scanned: str
    archived: str
    sample_rate: str
    locale: str
    quantity: str
    phone: str
    status_label: str


def to_cursor_manifest_view(item: CursorManifest) -> CursorManifestView:
    return CursorManifestView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 120),
        capacity=str(item.capacity),
        bytes_scanned=str(item.bytes_scanned),
        archived=f"{item.archived}",
        sample_rate=format(item.sample_rate, ".2f"),
        locale=item.locale,
        quantity=str(item.quantity),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_cursor_manifest_views(items: list[CursorManifest]) -> list[CursorManifestView]:
    views: list[CursorManifestView] = []
    for item in items:
        views.append(to_cursor_manifest_view(item))
    return views


def sum_cursor_manifest_view(view: CursorManifestView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_capacity) + float(parsed_bytes_scanned) + parsed_sample_rate


def probe_cursor_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def cursor_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_cursor_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
