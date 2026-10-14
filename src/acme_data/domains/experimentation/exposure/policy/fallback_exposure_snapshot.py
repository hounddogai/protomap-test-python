"""Fallback exposure snapshots: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackExposureSnapshotStatus(StrEnum):
    """Where a fallback exposure snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackExposureSnapshot:
    """The record of a fallback exposure snapshot and its current status."""

    code: str
    title: str
    ceiling: float
    sample_rate: float
    feature_name: str
    owner_team: str
    attempts: int
    starts_at: int
    window_days: int
    job_id: str
    status: FallbackExposureSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExposureSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackExposureSnapshotStatus) -> bool:
        match self.status:
            case FallbackExposureSnapshotStatus.REQUESTED:
                match next_:
                    case FallbackExposureSnapshotStatus.REVOKED:
                        return True
                return False
            case FallbackExposureSnapshotStatus.GRANTED:
                return next_ == FallbackExposureSnapshotStatus.REVOKED or next_ == FallbackExposureSnapshotStatus.EXPIRED
            case FallbackExposureSnapshotStatus.REVOKED:
                return next_ == FallbackExposureSnapshotStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackExposureSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback exposure snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback exposure snapshot'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.sample_rate + float(self.window_days), 2)

    def copy(self) -> FallbackExposureSnapshot:
        return FallbackExposureSnapshot(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            sample_rate=self.sample_rate,
            feature_name=self.feature_name,
            owner_team=self.owner_team,
            attempts=self.attempts,
            starts_at=self.starts_at,
            window_days=self.window_days,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_exposure_snapshot(code: str, title: str) -> FallbackExposureSnapshot:
    """Starts a fallback exposure snapshot in status requested."""
    return FallbackExposureSnapshot(
        code=code,
        title=title,
        ceiling=0.0,
        sample_rate=0.0,
        feature_name="",
        owner_team="",
        attempts=0,
        starts_at=0,
        window_days=0,
        job_id="",
        status=FallbackExposureSnapshotStatus.REQUESTED,
    )


class FallbackExposureSnapshotStore(Protocol):
    """Keeps fallback exposure snapshots by code."""

    def find(self, code: str) -> FallbackExposureSnapshot | None: ...

    def save(self, item: FallbackExposureSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExposureSnapshot]: ...


@dataclass
class MemoryFallbackExposureSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExposureSnapshot]
    order: list[str]

    def find(self, code: str) -> FallbackExposureSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExposureSnapshot) -> None:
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

    def list(self) -> list[FallbackExposureSnapshot]:
        out: list[FallbackExposureSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_exposure_snapshot_store() -> FallbackExposureSnapshotStore:
    return MemoryFallbackExposureSnapshotStore(items={}, order=[])


@dataclass
class CachedFallbackExposureSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExposureSnapshotStore
    entries: dict[str, FallbackExposureSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExposureSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExposureSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExposureSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExposureSnapshot]:
        return self.inner.list()


def new_cached_fallback_exposure_snapshot_store(
    inner: MemoryFallbackExposureSnapshotStore,
    ttl: int,
    clock: Clock,
) -> FallbackExposureSnapshotStore:
    return CachedFallbackExposureSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExposureSnapshotQuery:
    """Selects fallback exposure snapshots. Empty fields match all."""

    owner_team: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExposureSnapshot) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExposureSnapshot]) -> list[FallbackExposureSnapshot]:
        matched: list[FallbackExposureSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_exposure_snapshots(
    store: FallbackExposureSnapshotStore,
    query: FallbackExposureSnapshotQuery,
) -> list[FallbackExposureSnapshot]:
    return query.apply(store.list())


class FallbackExposureSnapshotFactor(Protocol):
    """One step of the fallback exposure snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExposureSnapshot, value: float) -> float: ...


@dataclass
class FlaggedFallbackExposureSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackExposureSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackExposureSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExposureSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackExposureSnapshotWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: FallbackExposureSnapshot, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class PercentFallbackExposureSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackExposureSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackExposureSnapshotEngine:
    """Runs the fallback exposure snapshot steps in order and keeps a trace of each."""

    steps: list[FallbackExposureSnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackExposureSnapshot) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackExposureSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_exposure_snapshot_engine(flags: Registry) -> FallbackExposureSnapshotEngine:
    return FallbackExposureSnapshotEngine(
        steps=[FlaggedFallbackExposureSnapshotAdjuster(flags=flags, flag="fallback-exposure-snapshot-rolling", percent=-3.5), CapFallbackExposureSnapshotAdjuster(cap=42609.0), FallbackExposureSnapshotWindowDaysOffsetAdjuster(weight=1.5), PercentFallbackExposureSnapshotAdjuster(percent=13.2)],
        trace=[],
        floor=4.8,
        ceiling=10258.7,
    )


@dataclass
class FallbackExposureSnapshotReport:
    """Totals of fallback exposure snapshots by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_fallback_exposure_snapshot_report(
    title: str,
    items: list[FallbackExposureSnapshot],
    clock: Clock,
) -> FallbackExposureSnapshotReport:
    groups: dict[str, list[FallbackExposureSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackExposureSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return FallbackExposureSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_exposure_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_fallback_exposure_snapshot_code(code: str) -> str:
    """Puts a fallback exposure snapshot code in its canonical FES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FES-"):
        return clean
    return f"FES-{clean.replace(' ', '-')}"
