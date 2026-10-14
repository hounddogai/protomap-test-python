"""Query plan snapshots: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class QueryPlanSnapshotStatus(StrEnum):
    """Where a query plan snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryPlanSnapshot:
    """A query plan snapshot as the query plan team keeps it."""

    code: str
    name: str
    duration_minutes: int
    attributes: dict[str, str]
    row_count: int
    status: QueryPlanSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanSnapshotStatus) -> bool:
        match self.status:
            case QueryPlanSnapshotStatus.NEW:
                match next_:
                    case QueryPlanSnapshotStatus.QUEUED:
                        return True
                return False
            case QueryPlanSnapshotStatus.QUEUED:
                match next_:
                    case QueryPlanSnapshotStatus.DONE:
                        return True
                return False
            case QueryPlanSnapshotStatus.RUNNING:
                return next_ == QueryPlanSnapshotStatus.DONE
            case QueryPlanSnapshotStatus.DONE:
                match next_:
                    case QueryPlanSnapshotStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(float(self.row_count) - float(self.duration_minutes), 2)

    def copy(self) -> QueryPlanSnapshot:
        return QueryPlanSnapshot(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            attributes=self.attributes,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_plan_snapshot(code: str, name: str) -> QueryPlanSnapshot:
    """Starts a query plan snapshot in status new."""
    return QueryPlanSnapshot(
        code=code,
        name=name,
        duration_minutes=0,
        attributes={},
        row_count=0,
        status=QueryPlanSnapshotStatus.NEW,
    )


class QueryPlanSnapshotStore(Protocol):
    """Keeps query plan snapshots by code."""

    def find(self, code: str) -> QueryPlanSnapshot | None: ...

    def save(self, item: QueryPlanSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanSnapshot]: ...


@dataclass
class MemoryQueryPlanSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanSnapshot]
    order: list[str]

    def find(self, code: str) -> QueryPlanSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanSnapshot) -> None:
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

    def list(self) -> list[QueryPlanSnapshot]:
        out: list[QueryPlanSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_snapshot_store() -> QueryPlanSnapshotStore:
    return MemoryQueryPlanSnapshotStore(items={}, order=[])


@dataclass
class CachedQueryPlanSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanSnapshotStore
    entries: dict[str, QueryPlanSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanSnapshot]:
        return self.inner.list()


def new_cached_query_plan_snapshot_store(
    inner: MemoryQueryPlanSnapshotStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanSnapshotStore:
    return CachedQueryPlanSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanSnapshotQuery:
    """Selects query plan snapshots. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanSnapshot]) -> list[QueryPlanSnapshot]:
        matched: list[QueryPlanSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_snapshots(
    store: QueryPlanSnapshotStore,
    query: QueryPlanSnapshotQuery,
) -> list[QueryPlanSnapshot]:
    return query.apply(store.list())


class QueryPlanSnapshotStep(Protocol):
    """One step of the query plan snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanSnapshot, value: float) -> float: ...


@dataclass
class CapQueryPlanSnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanSnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentQueryPlanSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryPlanSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanSnapshotEngine:
    """Runs the query plan snapshot steps in order and keeps a trace of each."""

    steps: list[QueryPlanSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QueryPlanSnapshot) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[QueryPlanSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_query_plan_snapshot_engine() -> QueryPlanSnapshotEngine:
    return QueryPlanSnapshotEngine(
        steps=[CapQueryPlanSnapshotAdjuster(cap=16443.0), PercentQueryPlanSnapshotAdjuster(percent=-5.5), RoundingQueryPlanSnapshotAdjuster(step=1.0)],
        trace=[],
        floor=0.9,
        ceiling=38368.2,
    )


def query_plan_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70880.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70880.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_query_plan_snapshot_code(code: str) -> str:
    """Puts a query plan snapshot code in its canonical QPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPS-"):
        return clean
    return f"QPS-{clean.replace(' ', '-')}"


def query_plan_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_query_plan_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
