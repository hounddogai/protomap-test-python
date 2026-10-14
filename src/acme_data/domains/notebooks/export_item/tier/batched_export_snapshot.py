"""Batched export snapshots: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_threshold.weighted_parameter_threshold import (
    WeightedParameterThreshold,
    normalize_weighted_parameter_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedExportSnapshotStatus(StrEnum):
    """Where a batched export snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedExportSnapshot:
    """One batched export snapshot, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    archived: bool
    contact_email: str
    revision: int
    attributes: dict[str, str]
    source: str
    duration_minutes: int
    partition: str
    checksum: str
    status: BatchedExportSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExportSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedExportSnapshotStatus) -> bool:
        match self.status:
            case BatchedExportSnapshotStatus.PROPOSED:
                return next_ == BatchedExportSnapshotStatus.APPROVED or next_ == BatchedExportSnapshotStatus.WITHDRAWN
            case BatchedExportSnapshotStatus.APPROVED:
                return next_ == BatchedExportSnapshotStatus.REJECTED or next_ == BatchedExportSnapshotStatus.WITHDRAWN
            case BatchedExportSnapshotStatus.REJECTED:
                match next_:
                    case BatchedExportSnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedExportSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched export snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'batched export snapshot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.revision) * float(self.duration_minutes), 2)

    def copy(self) -> BatchedExportSnapshot:
        return BatchedExportSnapshot(
            code=self.code,
            name=self.name,
            locale=self.locale,
            archived=self.archived,
            contact_email=self.contact_email,
            revision=self.revision,
            attributes=self.attributes,
            source=self.source,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_export_snapshot(code: str, name: str) -> BatchedExportSnapshot:
    """Starts a batched export snapshot in status proposed."""
    return BatchedExportSnapshot(
        code=code,
        name=name,
        locale="",
        archived=False,
        contact_email="",
        revision=0,
        attributes={},
        source="",
        duration_minutes=0,
        partition="",
        checksum="",
        status=BatchedExportSnapshotStatus.PROPOSED,
    )


class BatchedExportSnapshotStore(Protocol):
    """Keeps batched export snapshots by code."""

    def find(self, code: str) -> BatchedExportSnapshot | None: ...

    def save(self, item: BatchedExportSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExportSnapshot]: ...


@dataclass
class MemoryBatchedExportSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExportSnapshot]
    order: list[str]

    def find(self, code: str) -> BatchedExportSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExportSnapshot) -> None:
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

    def list(self) -> list[BatchedExportSnapshot]:
        out: list[BatchedExportSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_export_snapshot_store() -> BatchedExportSnapshotStore:
    return MemoryBatchedExportSnapshotStore(items={}, order=[])


@dataclass
class CachedBatchedExportSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExportSnapshotStore
    entries: dict[str, BatchedExportSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExportSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExportSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExportSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExportSnapshot]:
        return self.inner.list()


def new_cached_batched_export_snapshot_store(
    inner: MemoryBatchedExportSnapshotStore,
    ttl: int,
    clock: Clock,
) -> BatchedExportSnapshotStore:
    return CachedBatchedExportSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExportSnapshotQuery:
    """Selects batched export snapshots. Empty fields match all."""

    locale: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExportSnapshot) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExportSnapshot]) -> list[BatchedExportSnapshot]:
        matched: list[BatchedExportSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_export_snapshots(
    store: BatchedExportSnapshotStore,
    query: BatchedExportSnapshotQuery,
) -> list[BatchedExportSnapshot]:
    return query.apply(store.list())


class BatchedExportSnapshotAdjuster(Protocol):
    """One step of the batched export snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExportSnapshot, value: float) -> float: ...


@dataclass
class TieredBatchedExportSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExportSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedExportSnapshotDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: BatchedExportSnapshot, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapBatchedExportSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExportSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumBatchedExportSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExportSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedExportSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedExportSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBatchedExportSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedExportSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedExportSnapshotEngine:
    """Runs the batched export snapshot steps in order and keeps a trace of each."""

    steps: list[BatchedExportSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedExportSnapshot) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedExportSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_export_snapshot_engine(flags: Registry) -> BatchedExportSnapshotEngine:
    return BatchedExportSnapshotEngine(
        steps=[TieredBatchedExportSnapshotAdjuster(bounds=[8243.0, 9236.0], rates=[1.11, 1.03]), BatchedExportSnapshotDurationMinutesOffsetAdjuster(weight=0.77), CapBatchedExportSnapshotAdjuster(cap=8870.0), MinimumBatchedExportSnapshotAdjuster(minimum=44.8), PercentBatchedExportSnapshotAdjuster(percent=-22.6), FlaggedBatchedExportSnapshotAdjuster(flags=flags, flag="batched-export-snapshot-batched", percent=0.7)],
        trace=[],
        floor=1.2,
        ceiling=20460.3,
    )


def batched_export_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def batched_export_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_export_snapshot_code(code: str) -> str:
    """Puts a batched export snapshot code in its canonical BES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BES-"):
        return clean
    return f"BES-{clean.replace(' ', '-')}"


def probe_batched_export_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-export-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_parameter_thresholds_for_snapshot(
    items: list[WeightedParameterThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_batched_export_snapshots_from_threshold(
    items: list[WeightedParameterThreshold],
) -> list[BatchedExportSnapshot]:
    out: list[BatchedExportSnapshot] = []
    for item in items:
        derived = new_batched_export_snapshot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_batched_export_snapshot(item: BatchedExportSnapshot) -> str:
    return normalize_weighted_parameter_threshold_code(item.code)
