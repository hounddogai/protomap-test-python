"""Parameter snapshots: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class ParameterSnapshotStatus(StrEnum):
    """Where a parameter snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ParameterSnapshot:
    """One parameter snapshot, with what the planners need to act on it."""

    code: str
    label: str
    threshold: float
    schema_version: int
    priority: int
    created_at: int
    column: str
    status: ParameterSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ParameterSnapshotStatus) -> bool:
        match self.status:
            case ParameterSnapshotStatus.IDLE:
                return next_ == ParameterSnapshotStatus.WARMING or next_ == ParameterSnapshotStatus.STOPPED
            case ParameterSnapshotStatus.WARMING:
                return next_ == ParameterSnapshotStatus.STOPPED
            case ParameterSnapshotStatus.READY:
                match next_:
                    case ParameterSnapshotStatus.DRAINING:
                        return True
                return False
            case ParameterSnapshotStatus.DRAINING:
                return next_ == ParameterSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: ParameterSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'parameter snapshot'} {self.code}"

    def projected_load(self) -> float:
        return round(self.threshold - float(self.created_at), 2)

    def copy(self) -> ParameterSnapshot:
        return ParameterSnapshot(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            schema_version=self.schema_version,
            priority=self.priority,
            created_at=self.created_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_parameter_snapshot(code: str, label: str) -> ParameterSnapshot:
    """Starts a parameter snapshot in status idle."""
    return ParameterSnapshot(
        code=code,
        label=label,
        threshold=0.0,
        schema_version=0,
        priority=0,
        created_at=0,
        column="",
        status=ParameterSnapshotStatus.IDLE,
    )


class ParameterSnapshotStore(Protocol):
    """Keeps parameter snapshots by code."""

    def find(self, code: str) -> ParameterSnapshot | None: ...

    def save(self, item: ParameterSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterSnapshot]: ...


@dataclass
class MemoryParameterSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterSnapshot]
    order: list[str]

    def find(self, code: str) -> ParameterSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterSnapshot) -> None:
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

    def list(self) -> list[ParameterSnapshot]:
        out: list[ParameterSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_snapshot_store() -> ParameterSnapshotStore:
    return MemoryParameterSnapshotStore(items={}, order=[])


@dataclass
class CachedParameterSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterSnapshotStore
    entries: dict[str, ParameterSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterSnapshot]:
        return self.inner.list()


def new_cached_parameter_snapshot_store(
    inner: MemoryParameterSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ParameterSnapshotStore:
    return CachedParameterSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterSnapshotQuery:
    """Selects parameter snapshots. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterSnapshot]) -> list[ParameterSnapshot]:
        matched: list[ParameterSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_snapshots(
    store: ParameterSnapshotStore,
    query: ParameterSnapshotQuery,
) -> list[ParameterSnapshot]:
    return query.apply(store.list())


class ParameterSnapshotAdjuster(Protocol):
    """One step of the parameter snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterSnapshot, value: float) -> float: ...


@dataclass
class FlaggedParameterSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumParameterSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredParameterSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ParameterSnapshotThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ParameterSnapshot, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class LabelParameterSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ParameterSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentParameterSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterSnapshotEngine:
    """Runs the parameter snapshot steps in order and keeps a trace of each."""

    steps: list[ParameterSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterSnapshot) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_snapshot_engine(flags: Registry) -> ParameterSnapshotEngine:
    return ParameterSnapshotEngine(
        steps=[FlaggedParameterSnapshotAdjuster(flags=flags, flag="parameter-snapshot-pending", percent=-4.4), MinimumParameterSnapshotAdjuster(minimum=46.3), TieredParameterSnapshotAdjuster(bounds=[17.0, 6553.0, 7429.0, 8408.0], rates=[1.01, 0.91, 1.09, 1.17]), ParameterSnapshotThresholdOffsetAdjuster(weight=0.17), LabelParameterSnapshotAdjuster(factors={"central": 0.9, "south": 0.87, "online": 1.39}), PercentParameterSnapshotAdjuster(percent=-24.2)],
        trace=[],
        floor=2.6,
        ceiling=69243.2,
    )


@dataclass
class ParameterSnapshotView:
    """How screens and exports show a parameter snapshot."""

    code: str
    label: str
    threshold: str
    schema_version_text: str
    priority: str
    created_at: str
    column: str
    status_label: str


def to_parameter_snapshot_view(item: ParameterSnapshot) -> ParameterSnapshotView:
    return ParameterSnapshotView(
        code=truncate(item.code, 64),
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        schema_version_text=str(item.schema_version),
        priority=str(item.priority),
        created_at=str(item.created_at),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_parameter_snapshot_views(items: list[ParameterSnapshot]) -> list[ParameterSnapshotView]:
    views: list[ParameterSnapshotView] = []
    for item in items:
        views.append(to_parameter_snapshot_view(item))
    return views


def sum_parameter_snapshot_view(view: ParameterSnapshotView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_schema_version = int(view.schema_version_text)
    parsed_priority = int(view.priority)
    return parsed_threshold + float(parsed_schema_version) + float(parsed_priority)


def parameter_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_parameter_snapshot(score: float) -> str:
    """Names the band a parameter snapshot score falls in."""
    if score < 14.4:
        return "critical"
    if score < 48.5:
        return "watch"
    return "ok"


def parameter_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17332.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17332.0:
            break
        spent += amount
        accepted += 1
    return accepted
