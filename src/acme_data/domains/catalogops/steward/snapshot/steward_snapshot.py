"""Steward snapshots: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.window.domain_group import DomainGroup
from acme_data.domains.catalogops.domain.window.domain_window import normalize_domain_window_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class StewardSnapshotStatus(StrEnum):
    """Where a steward snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardSnapshot:
    """A steward snapshot as the steward team keeps it."""

    code: str
    label: str
    title: str
    expires_at: int
    freshness_hours: int
    owner_id: str
    archived: bool
    maximum: float
    category: str
    status: StewardSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardSnapshotStatus) -> bool:
        match self.status:
            case StewardSnapshotStatus.REQUESTED:
                match next_:
                    case StewardSnapshotStatus.GRANTED | StewardSnapshotStatus.EXPIRED:
                        return True
                return False
            case StewardSnapshotStatus.GRANTED:
                match next_:
                    case StewardSnapshotStatus.REVOKED | StewardSnapshotStatus.EXPIRED:
                        return True
                return False
            case StewardSnapshotStatus.REVOKED:
                return next_ == StewardSnapshotStatus.EXPIRED
        return False

    def move_to(self, next_: StewardSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'steward snapshot'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) - float(self.freshness_hours), 2)

    def copy(self) -> StewardSnapshot:
        return StewardSnapshot(
            code=self.code,
            label=self.label,
            title=self.title,
            expires_at=self.expires_at,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            archived=self.archived,
            maximum=self.maximum,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_steward_snapshot(code: str, label: str) -> StewardSnapshot:
    """Starts a steward snapshot in status requested."""
    return StewardSnapshot(
        code=code,
        label=label,
        title="",
        expires_at=0,
        freshness_hours=0,
        owner_id="",
        archived=False,
        maximum=0.0,
        category="",
        status=StewardSnapshotStatus.REQUESTED,
    )


class StewardSnapshotStore(Protocol):
    """Keeps steward snapshots by code."""

    def find(self, code: str) -> StewardSnapshot | None: ...

    def save(self, item: StewardSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardSnapshot]: ...


@dataclass
class MemoryStewardSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardSnapshot]
    order: list[str]

    def find(self, code: str) -> StewardSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardSnapshot) -> None:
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

    def list(self) -> list[StewardSnapshot]:
        out: list[StewardSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_snapshot_store() -> StewardSnapshotStore:
    return MemoryStewardSnapshotStore(items={}, order=[])


@dataclass
class CachedStewardSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardSnapshotStore
    entries: dict[str, StewardSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardSnapshot]:
        return self.inner.list()


def new_cached_steward_snapshot_store(
    inner: MemoryStewardSnapshotStore,
    ttl: int,
    clock: Clock,
) -> StewardSnapshotStore:
    return CachedStewardSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardSnapshotQuery:
    """Selects steward snapshots. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardSnapshot) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardSnapshot]) -> list[StewardSnapshot]:
        matched: list[StewardSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_snapshots(store: StewardSnapshotStore, query: StewardSnapshotQuery) -> list[StewardSnapshot]:
    return query.apply(store.list())


class StewardSnapshotStep(Protocol):
    """One step of the steward snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardSnapshot, value: float) -> float: ...


@dataclass
class PercentStewardSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStewardSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStewardSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStewardSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StewardSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StewardSnapshotEngine:
    """Runs the steward snapshot steps in order and keeps a trace of each."""

    steps: list[StewardSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StewardSnapshot) -> float:
        current = item.adjusted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_steward_snapshot_engine(flags: Registry) -> StewardSnapshotEngine:
    return StewardSnapshotEngine(
        steps=[PercentStewardSnapshotAdjuster(percent=-1.5), CapStewardSnapshotAdjuster(cap=25154.0), TieredStewardSnapshotAdjuster(bounds=[148.0, 773.0, 8459.0, 9955.0], rates=[1.2, 1.05, 0.93, 1.18]), FlaggedStewardSnapshotAdjuster(flags=flags, flag="steward-snapshot-seasonal", percent=-9.6)],
        trace=[],
        floor=2.8,
        ceiling=41425.8,
    )


@dataclass
class StewardSnapshotView:
    """How screens and exports show a steward snapshot."""

    code: str
    label_text: str
    title_text: str
    expires_at: str
    freshness_hours: str
    owner_id: str
    archived: str
    maximum: str
    category: str
    status_label: str


def to_steward_snapshot_view(item: StewardSnapshot) -> StewardSnapshotView:
    return StewardSnapshotView(
        code=item.code,
        label_text=truncate(item.label, 80),
        title_text=item.title,
        expires_at=str(item.expires_at),
        freshness_hours=str(item.freshness_hours),
        owner_id=truncate(item.owner_id, 40),
        archived=f"{item.archived}",
        maximum=format(item.maximum, ".2f"),
        category=truncate(item.category, 120),
        status_label=f"{item.status}".upper(),
    )


def to_steward_snapshot_views(items: list[StewardSnapshot]) -> list[StewardSnapshotView]:
    views: list[StewardSnapshotView] = []
    for item in items:
        views.append(to_steward_snapshot_view(item))
    return views


def sum_steward_snapshot_view(view: StewardSnapshotView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_maximum = float(view.maximum)
    return float(parsed_expires_at) + float(parsed_freshness_hours) + parsed_maximum


def merge_steward_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_steward_snapshot(score: float) -> str:
    """Names the band a steward snapshot score falls in."""
    if score < 4.7:
        return "low"
    if score < 42.7:
        return "medium"
    if score < 90.2:
        return "ok"
    return "watch"


def summarize_domain_groups_for_snapshot(items: list[DomainGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_steward_snapshots_from_group(items: list[DomainGroup]) -> list[StewardSnapshot]:
    out: list[StewardSnapshot] = []
    for item in items:
        derived = new_steward_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_steward_snapshot(item: StewardSnapshot) -> str:
    return normalize_domain_window_code(item.code)
