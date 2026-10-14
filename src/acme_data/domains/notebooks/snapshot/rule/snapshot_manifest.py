"""Snapshot manifests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotManifestStatus(StrEnum):
    """Where a snapshot manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SnapshotManifest:
    """One snapshot manifest, with what the planners need to act on it."""

    code: str
    name: str
    ceiling: float
    visible: bool
    contact_email: str
    revision: int
    version: int
    region: str
    notes: str
    starts_at: int
    model_id: str
    status: SnapshotManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SnapshotManifestStatus) -> bool:
        match self.status:
            case SnapshotManifestStatus.PLANNED:
                match next_:
                    case SnapshotManifestStatus.COMPLETED:
                        return True
                return False
            case SnapshotManifestStatus.SCHEDULED:
                return next_ == SnapshotManifestStatus.CANCELLED
            case SnapshotManifestStatus.IN_PROGRESS:
                return next_ == SnapshotManifestStatus.COMPLETED or next_ == SnapshotManifestStatus.CANCELLED
            case SnapshotManifestStatus.COMPLETED:
                return next_ == SnapshotManifestStatus.CANCELLED
        return False

    def move_to(self, next_: SnapshotManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(float(self.version) * float(self.revision), 2)

    def copy(self) -> SnapshotManifest:
        return SnapshotManifest(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            visible=self.visible,
            contact_email=self.contact_email,
            revision=self.revision,
            version=self.version,
            region=self.region,
            notes=self.notes,
            starts_at=self.starts_at,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_snapshot_manifest(code: str, name: str) -> SnapshotManifest:
    """Starts a snapshot manifest in status planned."""
    return SnapshotManifest(
        code=code,
        name=name,
        ceiling=0.0,
        visible=False,
        contact_email="",
        revision=0,
        version=0,
        region="",
        notes="",
        starts_at=0,
        model_id="",
        status=SnapshotManifestStatus.PLANNED,
    )


class SnapshotManifestStore(Protocol):
    """Keeps snapshot manifests by code."""

    def find(self, code: str) -> SnapshotManifest | None: ...

    def save(self, item: SnapshotManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotManifest]: ...


@dataclass
class MemorySnapshotManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotManifest]
    order: list[str]

    def find(self, code: str) -> SnapshotManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotManifest) -> None:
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

    def list(self) -> list[SnapshotManifest]:
        out: list[SnapshotManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_manifest_store() -> SnapshotManifestStore:
    return MemorySnapshotManifestStore(items={}, order=[])


@dataclass
class CachedSnapshotManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotManifestStore
    entries: dict[str, SnapshotManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotManifest]:
        return self.inner.list()


def new_cached_snapshot_manifest_store(
    inner: MemorySnapshotManifestStore,
    ttl: int,
    clock: Clock,
) -> SnapshotManifestStore:
    return CachedSnapshotManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotManifestQuery:
    """Selects snapshot manifests. Empty fields match all."""

    region: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotManifest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotManifest]) -> list[SnapshotManifest]:
        matched: list[SnapshotManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_manifests(store: SnapshotManifestStore, query: SnapshotManifestQuery) -> list[SnapshotManifest]:
    return query.apply(store.list())


class SnapshotManifestStep(Protocol):
    """One step of the snapshot manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotManifest, value: float) -> float: ...


@dataclass
class TieredSnapshotManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SnapshotManifestCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: SnapshotManifest, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class FlaggedSnapshotManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotManifestEngine:
    """Runs the snapshot manifest steps in order and keeps a trace of each."""

    steps: list[SnapshotManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SnapshotManifest) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_snapshot_manifest_engine(flags: Registry) -> SnapshotManifestEngine:
    return SnapshotManifestEngine(
        steps=[TieredSnapshotManifestAdjuster(bounds=[124.0, 3693.0, 7837.0, 9354.0], rates=[1.17, 1.02, 1.04, 0.95]), SnapshotManifestCeilingOffsetAdjuster(weight=1.92), FlaggedSnapshotManifestAdjuster(flags=flags, flag="snapshot-manifest-fallback", percent=0.8)],
        trace=[],
        floor=0.0,
        ceiling=29904.8,
    )


@dataclass
class SnapshotManifestReport:
    """Totals of snapshot manifests by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_snapshot_manifest_report(
    title: str,
    items: list[SnapshotManifest],
    clock: Clock,
) -> SnapshotManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def snapshot_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14919.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14919.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_snapshot_manifest_code(code: str) -> str:
    """Puts a snapshot manifest code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"


def merge_snapshot_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_snapshot_manifest(score: float) -> str:
    """Names the band a snapshot manifest score falls in."""
    if score < 57.0:
        return "ok"
    if score < 70.3:
        return "elevated"
    if score < 77.3:
        return "medium"
    if score < 82.8:
        return "low"
    return "minimal"
