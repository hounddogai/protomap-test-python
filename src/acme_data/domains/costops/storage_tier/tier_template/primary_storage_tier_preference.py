"""Primary storage tier preferences: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryStorageTierPreferenceStatus(StrEnum):
    """Where a primary storage tier preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryStorageTierPreference:
    """A primary storage tier preference. Its code is unique within a tenant."""

    code: str
    name: str
    row_count: int
    rate: float
    title: str
    reviewer: str
    version: int
    weight: float
    model_id: str
    status: PrimaryStorageTierPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryStorageTierPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryStorageTierPreferenceStatus) -> bool:
        match self.status:
            case PrimaryStorageTierPreferenceStatus.REQUESTED:
                match next_:
                    case PrimaryStorageTierPreferenceStatus.GRANTED:
                        return True
                return False
            case PrimaryStorageTierPreferenceStatus.GRANTED:
                match next_:
                    case PrimaryStorageTierPreferenceStatus.EXPIRED:
                        return True
                return False
            case PrimaryStorageTierPreferenceStatus.REVOKED:
                return next_ == PrimaryStorageTierPreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryStorageTierPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary storage tier preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'primary storage tier preference'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.row_count) - self.weight, 2)

    def copy(self) -> PrimaryStorageTierPreference:
        return PrimaryStorageTierPreference(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            rate=self.rate,
            title=self.title,
            reviewer=self.reviewer,
            version=self.version,
            weight=self.weight,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_storage_tier_preference(code: str, name: str) -> PrimaryStorageTierPreference:
    """Starts a primary storage tier preference in status requested."""
    return PrimaryStorageTierPreference(
        code=code,
        name=name,
        row_count=0,
        rate=0.0,
        title="",
        reviewer="",
        version=0,
        weight=0.0,
        model_id="",
        status=PrimaryStorageTierPreferenceStatus.REQUESTED,
    )


class PrimaryStorageTierPreferenceStore(Protocol):
    """Keeps primary storage tier preferences by code."""

    def find(self, code: str) -> PrimaryStorageTierPreference | None: ...

    def save(self, item: PrimaryStorageTierPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryStorageTierPreference]: ...


@dataclass
class MemoryPrimaryStorageTierPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryStorageTierPreference]
    order: list[str]

    def find(self, code: str) -> PrimaryStorageTierPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryStorageTierPreference) -> None:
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

    def list(self) -> list[PrimaryStorageTierPreference]:
        out: list[PrimaryStorageTierPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_storage_tier_preference_store() -> PrimaryStorageTierPreferenceStore:
    return MemoryPrimaryStorageTierPreferenceStore(items={}, order=[])


@dataclass
class CachedPrimaryStorageTierPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryStorageTierPreferenceStore
    entries: dict[str, PrimaryStorageTierPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryStorageTierPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryStorageTierPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryStorageTierPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryStorageTierPreference]:
        return self.inner.list()


def new_cached_primary_storage_tier_preference_store(
    inner: MemoryPrimaryStorageTierPreferenceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryStorageTierPreferenceStore:
    return CachedPrimaryStorageTierPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryStorageTierPreferenceQuery:
    """Selects primary storage tier preferences. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryStorageTierPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryStorageTierPreference]) -> list[PrimaryStorageTierPreference]:
        matched: list[PrimaryStorageTierPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_storage_tier_preferences(
    store: PrimaryStorageTierPreferenceStore,
    query: PrimaryStorageTierPreferenceQuery,
) -> list[PrimaryStorageTierPreference]:
    return query.apply(store.list())


@dataclass
class PrimaryStorageTierPreferenceReport:
    """Totals of primary storage tier preferences by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_primary_storage_tier_preference_report(
    title: str,
    items: list[PrimaryStorageTierPreference],
    clock: Clock,
) -> PrimaryStorageTierPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryStorageTierPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_storage_tier_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_storage_tier_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_primary_storage_tier_preference_code(code: str) -> str:
    """Puts a primary storage tier preference code in its canonical PSTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSTP-"):
        return clean
    return f"PSTP-{clean.replace(' ', '-')}"
