"""Global throttle snapshots: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.reservation.primary_connector_cycle import PrimaryConnectorCycle
from acme_data.domains.ingestion.connector.reservation.tiered_connector_cycle import classify_tiered_connector_cycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalThrottleSnapshotStatus(StrEnum):
    """Where a global throttle snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalThrottleSnapshot:
    """The record of a global throttle snapshot and its current status."""

    code: str
    title: str
    amount: float
    updated_at: int
    sequence: int
    attributes: dict[str, str]
    visible: bool
    status: GlobalThrottleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalThrottleSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalThrottleSnapshotStatus) -> bool:
        match self.status:
            case GlobalThrottleSnapshotStatus.DRAFT:
                match next_:
                    case GlobalThrottleSnapshotStatus.ACTIVE | GlobalThrottleSnapshotStatus.SUSPENDED:
                        return True
                return False
            case GlobalThrottleSnapshotStatus.PENDING:
                return next_ == GlobalThrottleSnapshotStatus.SUSPENDED or next_ == GlobalThrottleSnapshotStatus.CLOSED
            case GlobalThrottleSnapshotStatus.ACTIVE:
                return next_ == GlobalThrottleSnapshotStatus.SUSPENDED
            case GlobalThrottleSnapshotStatus.SUSPENDED:
                return next_ == GlobalThrottleSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: GlobalThrottleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global throttle snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'global throttle snapshot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.updated_at) + self.amount, 2)

    def copy(self) -> GlobalThrottleSnapshot:
        return GlobalThrottleSnapshot(
            code=self.code,
            title=self.title,
            amount=self.amount,
            updated_at=self.updated_at,
            sequence=self.sequence,
            attributes=self.attributes,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_throttle_snapshot(code: str, title: str) -> GlobalThrottleSnapshot:
    """Starts a global throttle snapshot in status draft."""
    return GlobalThrottleSnapshot(
        code=code,
        title=title,
        amount=0.0,
        updated_at=0,
        sequence=0,
        attributes={},
        visible=False,
        status=GlobalThrottleSnapshotStatus.DRAFT,
    )


class GlobalThrottleSnapshotStore(Protocol):
    """Keeps global throttle snapshots by code."""

    def find(self, code: str) -> GlobalThrottleSnapshot | None: ...

    def save(self, item: GlobalThrottleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalThrottleSnapshot]: ...


@dataclass
class MemoryGlobalThrottleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalThrottleSnapshot]
    order: list[str]

    def find(self, code: str) -> GlobalThrottleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalThrottleSnapshot) -> None:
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

    def list(self) -> list[GlobalThrottleSnapshot]:
        out: list[GlobalThrottleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_throttle_snapshot_store() -> GlobalThrottleSnapshotStore:
    return MemoryGlobalThrottleSnapshotStore(items={}, order=[])


@dataclass
class CachedGlobalThrottleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalThrottleSnapshotStore
    entries: dict[str, GlobalThrottleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalThrottleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalThrottleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalThrottleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalThrottleSnapshot]:
        return self.inner.list()


def new_cached_global_throttle_snapshot_store(
    inner: MemoryGlobalThrottleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> GlobalThrottleSnapshotStore:
    return CachedGlobalThrottleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalThrottleSnapshotQuery:
    """Selects global throttle snapshots. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalThrottleSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalThrottleSnapshot]) -> list[GlobalThrottleSnapshot]:
        matched: list[GlobalThrottleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_throttle_snapshots(
    store: GlobalThrottleSnapshotStore,
    query: GlobalThrottleSnapshotQuery,
) -> list[GlobalThrottleSnapshot]:
    return query.apply(store.list())


class GlobalThrottleSnapshotAdjuster(Protocol):
    """One step of the global throttle snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalThrottleSnapshot, value: float) -> float: ...


@dataclass
class FlaggedGlobalThrottleSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalThrottleSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalThrottleSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalThrottleSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalThrottleSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalThrottleSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalThrottleSnapshotEngine:
    """Runs the global throttle snapshot steps in order and keeps a trace of each."""

    steps: list[GlobalThrottleSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalThrottleSnapshot) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[GlobalThrottleSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_throttle_snapshot_engine(flags: Registry) -> GlobalThrottleSnapshotEngine:
    return GlobalThrottleSnapshotEngine(
        steps=[FlaggedGlobalThrottleSnapshotAdjuster(flags=flags, flag="global-throttle-snapshot-scheduled", percent=7.2), PercentGlobalThrottleSnapshotAdjuster(percent=-15.4), MinimumGlobalThrottleSnapshotAdjuster(minimum=42.4)],
        trace=[],
        floor=1.5,
        ceiling=59932.4,
    )


@dataclass
class GlobalThrottleSnapshotReport:
    """Totals of global throttle snapshots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_global_throttle_snapshot_report(
    title: str,
    items: list[GlobalThrottleSnapshot],
    clock: Clock,
) -> GlobalThrottleSnapshotReport:
    groups: dict[str, list[GlobalThrottleSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalThrottleSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return GlobalThrottleSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_throttle_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-throttle-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def global_throttle_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_throttle_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16299.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16299.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_connector_cycles_for_snapshot(items: list[PrimaryConnectorCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_global_throttle_snapshots_from_cycle(items: list[PrimaryConnectorCycle]) -> list[GlobalThrottleSnapshot]:
    out: list[GlobalThrottleSnapshot] = []
    for item in items:
        derived = new_global_throttle_snapshot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_global_throttle_snapshot(item: GlobalThrottleSnapshot) -> str:
    return classify_tiered_connector_cycle(item.weighted_volume())
