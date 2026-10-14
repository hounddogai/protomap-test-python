"""Strict schedule allocations: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictScheduleAllocationStatus(StrEnum):
    """Where a strict schedule allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictScheduleAllocation:
    """A strict schedule allocation. Its code is unique within a tenant."""

    code: str
    title: str
    minimum: float
    floor_value: float
    drift: float
    status: StrictScheduleAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictScheduleAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictScheduleAllocationStatus) -> bool:
        match self.status:
            case StrictScheduleAllocationStatus.IDLE:
                return next_ == StrictScheduleAllocationStatus.DRAINING or next_ == StrictScheduleAllocationStatus.STOPPED
            case StrictScheduleAllocationStatus.WARMING:
                return next_ == StrictScheduleAllocationStatus.READY
            case StrictScheduleAllocationStatus.READY:
                match next_:
                    case StrictScheduleAllocationStatus.DRAINING | StrictScheduleAllocationStatus.STOPPED:
                        return True
                return False
            case StrictScheduleAllocationStatus.DRAINING:
                match next_:
                    case StrictScheduleAllocationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictScheduleAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict schedule allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict schedule allocation'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.minimum * self.floor_value, 2)

    def copy(self) -> StrictScheduleAllocation:
        return StrictScheduleAllocation(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            floor_value=self.floor_value,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_schedule_allocation(code: str, title: str) -> StrictScheduleAllocation:
    """Starts a strict schedule allocation in status idle."""
    return StrictScheduleAllocation(
        code=code,
        title=title,
        minimum=0.0,
        floor_value=0.0,
        drift=0.0,
        status=StrictScheduleAllocationStatus.IDLE,
    )


class StrictScheduleAllocationStore(Protocol):
    """Keeps strict schedule allocations by code."""

    def find(self, code: str) -> StrictScheduleAllocation | None: ...

    def save(self, item: StrictScheduleAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictScheduleAllocation]: ...


@dataclass
class MemoryStrictScheduleAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictScheduleAllocation]
    order: list[str]

    def find(self, code: str) -> StrictScheduleAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictScheduleAllocation) -> None:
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

    def list(self) -> list[StrictScheduleAllocation]:
        out: list[StrictScheduleAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_schedule_allocation_store() -> StrictScheduleAllocationStore:
    return MemoryStrictScheduleAllocationStore(items={}, order=[])


@dataclass
class CachedStrictScheduleAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictScheduleAllocationStore
    entries: dict[str, StrictScheduleAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictScheduleAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictScheduleAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictScheduleAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictScheduleAllocation]:
        return self.inner.list()


def new_cached_strict_schedule_allocation_store(
    inner: MemoryStrictScheduleAllocationStore,
    ttl: int,
    clock: Clock,
) -> StrictScheduleAllocationStore:
    return CachedStrictScheduleAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictScheduleAllocationQuery:
    """Selects strict schedule allocations. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictScheduleAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictScheduleAllocation]) -> list[StrictScheduleAllocation]:
        matched: list[StrictScheduleAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_schedule_allocations(
    store: StrictScheduleAllocationStore,
    query: StrictScheduleAllocationQuery,
) -> list[StrictScheduleAllocation]:
    return query.apply(store.list())


class StrictScheduleAllocationFactor(Protocol):
    """One step of the strict schedule allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictScheduleAllocation, value: float) -> float: ...


@dataclass
class RoundingStrictScheduleAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictScheduleAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictScheduleAllocationDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: StrictScheduleAllocation, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TitleStrictScheduleAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictScheduleAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStrictScheduleAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictScheduleAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStrictScheduleAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictScheduleAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictScheduleAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictScheduleAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictScheduleAllocationEngine:
    """Runs the strict schedule allocation steps in order and keeps a trace of each."""

    steps: list[StrictScheduleAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictScheduleAllocation) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictScheduleAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_schedule_allocation_engine(flags: Registry) -> StrictScheduleAllocationEngine:
    return StrictScheduleAllocationEngine(
        steps=[RoundingStrictScheduleAllocationAdjuster(step=0.1), StrictScheduleAllocationDriftOffsetAdjuster(weight=1.81), TitleStrictScheduleAllocationAdjuster(factors={"retail": 1.06, "west": 0.91}), CapStrictScheduleAllocationAdjuster(cap=17166.0), FlaggedStrictScheduleAllocationAdjuster(flags=flags, flag="strict-schedule-allocation-seasonal", percent=9.6), TieredStrictScheduleAllocationAdjuster(bounds=[2223.0, 3334.0, 5027.0], rates=[1.07, 0.84, 0.92])],
        trace=[],
        floor=3.6,
        ceiling=79407.7,
    )


@dataclass
class StrictScheduleAllocationReport:
    """Totals of strict schedule allocations by title."""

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


def build_strict_schedule_allocation_report(
    title: str,
    items: list[StrictScheduleAllocation],
    clock: Clock,
) -> StrictScheduleAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictScheduleAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_schedule_allocation_code(code: str) -> str:
    """Puts a strict schedule allocation code in its canonical SSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSA-"):
        return clean
    return f"SSA-{clean.replace(' ', '-')}"


def merge_strict_schedule_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_schedule_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37945.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37945.0:
            break
        spent += amount
        accepted += 1
    return accepted
