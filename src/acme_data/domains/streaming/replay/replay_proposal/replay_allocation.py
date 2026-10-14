"""Replay allocations: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplayAllocationStatus(StrEnum):
    """Where a replay allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ReplayAllocation:
    """The record of a replay allocation and its current status."""

    code: str
    title: str
    visible: bool
    region: str
    pinned: bool
    locale: str
    description: str
    amount: float
    status: ReplayAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ReplayAllocationStatus) -> bool:
        match self.status:
            case ReplayAllocationStatus.DRAFT:
                match next_:
                    case ReplayAllocationStatus.ACTIVE | ReplayAllocationStatus.CLOSED:
                        return True
                return False
            case ReplayAllocationStatus.PENDING:
                match next_:
                    case ReplayAllocationStatus.ACTIVE | ReplayAllocationStatus.CLOSED:
                        return True
                return False
            case ReplayAllocationStatus.ACTIVE:
                return next_ == ReplayAllocationStatus.SUSPENDED or next_ == ReplayAllocationStatus.CLOSED
            case ReplayAllocationStatus.SUSPENDED:
                return next_ == ReplayAllocationStatus.CLOSED
        return False

    def move_to(self, next_: ReplayAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'replay allocation'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> ReplayAllocation:
        return ReplayAllocation(
            code=self.code,
            title=self.title,
            visible=self.visible,
            region=self.region,
            pinned=self.pinned,
            locale=self.locale,
            description=self.description,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_replay_allocation(code: str, title: str) -> ReplayAllocation:
    """Starts a replay allocation in status draft."""
    return ReplayAllocation(
        code=code,
        title=title,
        visible=False,
        region="",
        pinned=False,
        locale="",
        description="",
        amount=0.0,
        status=ReplayAllocationStatus.DRAFT,
    )


class ReplayAllocationStore(Protocol):
    """Keeps replay allocations by code."""

    def find(self, code: str) -> ReplayAllocation | None: ...

    def save(self, item: ReplayAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayAllocation]: ...


@dataclass
class MemoryReplayAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayAllocation]
    order: list[str]

    def find(self, code: str) -> ReplayAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayAllocation) -> None:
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

    def list(self) -> list[ReplayAllocation]:
        out: list[ReplayAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_allocation_store() -> ReplayAllocationStore:
    return MemoryReplayAllocationStore(items={}, order=[])


@dataclass
class CachedReplayAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayAllocationStore
    entries: dict[str, ReplayAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayAllocation]:
        return self.inner.list()


def new_cached_replay_allocation_store(
    inner: MemoryReplayAllocationStore,
    ttl: int,
    clock: Clock,
) -> ReplayAllocationStore:
    return CachedReplayAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayAllocationQuery:
    """Selects replay allocations. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayAllocation) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayAllocation]) -> list[ReplayAllocation]:
        matched: list[ReplayAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_allocations(store: ReplayAllocationStore, query: ReplayAllocationQuery) -> list[ReplayAllocation]:
    return query.apply(store.list())


class ReplayAllocationModifier(Protocol):
    """One step of the replay allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayAllocation, value: float) -> float: ...


@dataclass
class MinimumReplayAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplayAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredReplayAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ReplayAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingReplayAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplayAllocationEngine:
    """Runs the replay allocation steps in order and keeps a trace of each."""

    steps: list[ReplayAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ReplayAllocation) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ReplayAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_replay_allocation_engine() -> ReplayAllocationEngine:
    return ReplayAllocationEngine(
        steps=[MinimumReplayAllocationAdjuster(minimum=24.9), TieredReplayAllocationAdjuster(bounds=[401.0, 3347.0, 3385.0, 4786.0], rates=[0.98, 1.12, 1.05, 0.82]), RoundingReplayAllocationAdjuster(step=0.25)],
        trace=[],
        floor=3.9,
        ceiling=84962.9,
    )


@dataclass
class ReplayAllocationReport:
    """Totals of replay allocations by region."""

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


def build_replay_allocation_report(
    title: str,
    items: list[ReplayAllocation],
    clock: Clock,
) -> ReplayAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ReplayAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_replay_allocation(score: float) -> str:
    """Names the band a replay allocation score falls in."""
    if score < 41.4:
        return "low"
    if score < 42.9:
        return "high"
    if score < 52.0:
        return "medium"
    if score < 52.6:
        return "minimal"
    return "watch"


def replay_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_replay_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
