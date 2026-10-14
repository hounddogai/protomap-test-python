"""Storage tier manifests: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierManifestStatus(StrEnum):
    """Where a storage tier manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StorageTierManifest:
    """The record of a storage tier manifest and its current status."""

    code: str
    name: str
    locale: str
    amount: float
    margin: float
    retries: int
    ratio: float
    status: StorageTierManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StorageTierManifestStatus) -> bool:
        match self.status:
            case StorageTierManifestStatus.PLANNED:
                match next_:
                    case StorageTierManifestStatus.COMPLETED | StorageTierManifestStatus.CANCELLED:
                        return True
                return False
            case StorageTierManifestStatus.SCHEDULED:
                match next_:
                    case StorageTierManifestStatus.IN_PROGRESS:
                        return True
                return False
            case StorageTierManifestStatus.IN_PROGRESS:
                match next_:
                    case StorageTierManifestStatus.COMPLETED | StorageTierManifestStatus.CANCELLED:
                        return True
                return False
            case StorageTierManifestStatus.COMPLETED:
                match next_:
                    case StorageTierManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_load(self) -> float:
        return round(self.amount + self.margin, 2)

    def copy(self) -> StorageTierManifest:
        return StorageTierManifest(
            code=self.code,
            name=self.name,
            locale=self.locale,
            amount=self.amount,
            margin=self.margin,
            retries=self.retries,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_storage_tier_manifest(code: str, name: str) -> StorageTierManifest:
    """Starts a storage tier manifest in status planned."""
    return StorageTierManifest(
        code=code,
        name=name,
        locale="",
        amount=0.0,
        margin=0.0,
        retries=0,
        ratio=0.0,
        status=StorageTierManifestStatus.PLANNED,
    )


class StorageTierManifestStore(Protocol):
    """Keeps storage tier manifests by code."""

    def find(self, code: str) -> StorageTierManifest | None: ...

    def save(self, item: StorageTierManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierManifest]: ...


@dataclass
class MemoryStorageTierManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierManifest]
    order: list[str]

    def find(self, code: str) -> StorageTierManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierManifest) -> None:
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

    def list(self) -> list[StorageTierManifest]:
        out: list[StorageTierManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_manifest_store() -> StorageTierManifestStore:
    return MemoryStorageTierManifestStore(items={}, order=[])


@dataclass
class CachedStorageTierManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierManifestStore
    entries: dict[str, StorageTierManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierManifest]:
        return self.inner.list()


def new_cached_storage_tier_manifest_store(
    inner: MemoryStorageTierManifestStore,
    ttl: int,
    clock: Clock,
) -> StorageTierManifestStore:
    return CachedStorageTierManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierManifestQuery:
    """Selects storage tier manifests. Empty fields match all."""

    locale: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierManifest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierManifest]) -> list[StorageTierManifest]:
        matched: list[StorageTierManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_manifests(
    store: StorageTierManifestStore,
    query: StorageTierManifestQuery,
) -> list[StorageTierManifest]:
    return query.apply(store.list())


@dataclass
class StorageTierManifestView:
    """How screens and exports show a storage tier manifest."""

    code_text: str
    name_text: str
    locale: str
    amount: str
    margin: str
    retries: str
    ratio: str
    status_label: str


def to_storage_tier_manifest_view(item: StorageTierManifest) -> StorageTierManifestView:
    return StorageTierManifestView(
        code_text=truncate(item.code, 40),
        name_text=truncate(item.name, 40),
        locale=item.locale,
        amount=format(item.amount, ".2f"),
        margin=format(item.margin, ".2f"),
        retries=str(item.retries),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_manifest_views(items: list[StorageTierManifest]) -> list[StorageTierManifestView]:
    views: list[StorageTierManifestView] = []
    for item in items:
        views.append(to_storage_tier_manifest_view(item))
    return views


def sum_storage_tier_manifest_view(view: StorageTierManifestView) -> float:
    parsed_amount = float(view.amount)
    parsed_margin = float(view.margin)
    parsed_retries = int(view.retries)
    return parsed_amount + parsed_margin + float(parsed_retries)


@dataclass
class StorageTierManifestReport:
    """Totals of storage tier manifests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_storage_tier_manifest_report(
    title: str,
    items: list[StorageTierManifest],
    clock: Clock,
) -> StorageTierManifestReport:
    groups: dict[str, list[StorageTierManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return StorageTierManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_storage_tier_manifest_code(code: str) -> str:
    """Puts a storage tier manifest code in its canonical STM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STM-"):
        return clean
    return f"STM-{clean.replace(' ', '-')}"


def merge_storage_tier_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
