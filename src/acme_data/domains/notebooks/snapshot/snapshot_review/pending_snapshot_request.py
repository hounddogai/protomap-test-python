"""Pending snapshot requests: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingSnapshotRequestStatus(StrEnum):
    """Where a pending snapshot request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingSnapshotRequest:
    """One pending snapshot request, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    floor_value: float
    reviewer: str
    description: str
    capacity: int
    timezone: str
    created_at: int
    sequence: int
    cost: float
    status: PendingSnapshotRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSnapshotRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingSnapshotRequestStatus) -> bool:
        match self.status:
            case PendingSnapshotRequestStatus.NEW:
                match next_:
                    case PendingSnapshotRequestStatus.RUNNING:
                        return True
                return False
            case PendingSnapshotRequestStatus.QUEUED:
                return next_ == PendingSnapshotRequestStatus.FAILED
            case PendingSnapshotRequestStatus.RUNNING:
                return next_ == PendingSnapshotRequestStatus.DONE
            case PendingSnapshotRequestStatus.DONE:
                return next_ == PendingSnapshotRequestStatus.FAILED
        return False

    def move_to(self, next_: PendingSnapshotRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending snapshot request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.limit) - self.floor_value, 2)

    def copy(self) -> PendingSnapshotRequest:
        return PendingSnapshotRequest(
            code=self.code,
            name=self.name,
            limit=self.limit,
            floor_value=self.floor_value,
            reviewer=self.reviewer,
            description=self.description,
            capacity=self.capacity,
            timezone=self.timezone,
            created_at=self.created_at,
            sequence=self.sequence,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_snapshot_request(code: str, name: str) -> PendingSnapshotRequest:
    """Starts a pending snapshot request in status new."""
    return PendingSnapshotRequest(
        code=code,
        name=name,
        limit=0,
        floor_value=0.0,
        reviewer="",
        description="",
        capacity=0,
        timezone="",
        created_at=0,
        sequence=0,
        cost=0.0,
        status=PendingSnapshotRequestStatus.NEW,
    )


class PendingSnapshotRequestStore(Protocol):
    """Keeps pending snapshot requests by code."""

    def find(self, code: str) -> PendingSnapshotRequest | None: ...

    def save(self, item: PendingSnapshotRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingSnapshotRequest]: ...


@dataclass
class MemoryPendingSnapshotRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingSnapshotRequest]
    order: list[str]

    def find(self, code: str) -> PendingSnapshotRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingSnapshotRequest) -> None:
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

    def list(self) -> list[PendingSnapshotRequest]:
        out: list[PendingSnapshotRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_snapshot_request_store() -> PendingSnapshotRequestStore:
    return MemoryPendingSnapshotRequestStore(items={}, order=[])


@dataclass
class CachedPendingSnapshotRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingSnapshotRequestStore
    entries: dict[str, PendingSnapshotRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingSnapshotRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingSnapshotRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingSnapshotRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingSnapshotRequest]:
        return self.inner.list()


def new_cached_pending_snapshot_request_store(
    inner: MemoryPendingSnapshotRequestStore,
    ttl: int,
    clock: Clock,
) -> PendingSnapshotRequestStore:
    return CachedPendingSnapshotRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingSnapshotRequestQuery:
    """Selects pending snapshot requests. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingSnapshotRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingSnapshotRequest]) -> list[PendingSnapshotRequest]:
        matched: list[PendingSnapshotRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_snapshot_requests(
    store: PendingSnapshotRequestStore,
    query: PendingSnapshotRequestQuery,
) -> list[PendingSnapshotRequest]:
    return query.apply(store.list())


class PendingSnapshotRequestAdjuster(Protocol):
    """One step of the pending snapshot request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSnapshotRequest, value: float) -> float: ...


@dataclass
class NamePendingSnapshotRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingSnapshotRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingSnapshotRequestCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PendingSnapshotRequest, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CapPendingSnapshotRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingSnapshotRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPendingSnapshotRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingSnapshotRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingSnapshotRequestEngine:
    """Runs the pending snapshot request steps in order and keeps a trace of each."""

    steps: list[PendingSnapshotRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingSnapshotRequest) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[PendingSnapshotRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_snapshot_request_engine() -> PendingSnapshotRequestEngine:
    return PendingSnapshotRequestEngine(
        steps=[NamePendingSnapshotRequestAdjuster(factors={"south": 0.98}), PendingSnapshotRequestCostOffsetAdjuster(weight=0.13), CapPendingSnapshotRequestAdjuster(cap=41111.0), PercentPendingSnapshotRequestAdjuster(percent=-0.6)],
        trace=[],
        floor=5.0,
        ceiling=83471.9,
    )


@dataclass
class PendingSnapshotRequestReport:
    """Totals of pending snapshot requests by name."""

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


def build_pending_snapshot_request_report(
    title: str,
    items: list[PendingSnapshotRequest],
    clock: Clock,
) -> PendingSnapshotRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return PendingSnapshotRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_snapshot_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-snapshot-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_snapshot_request_code(code: str) -> str:
    """Puts a pending snapshot request code in its canonical PSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSR-"):
        return clean
    return f"PSR-{clean.replace(' ', '-')}"


def classify_pending_snapshot_request(score: float) -> str:
    """Names the band a pending snapshot request score falls in."""
    if score < 25.2:
        return "minimal"
    if score < 62.6:
        return "ok"
    if score < 99.0:
        return "high"
    if score < 99.1:
        return "critical"
    return "elevated"
