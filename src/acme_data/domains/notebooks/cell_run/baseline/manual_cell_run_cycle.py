"""Manual cell run cycles: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ManualCellRunCycleStatus(StrEnum):
    """Where a manual cell run cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualCellRunCycle:
    """A manual cell run cycle. Its code is unique within a tenant."""

    code: str
    label: str
    partition: str
    window_days: int
    retries: int
    grace_days: int
    checksum: str
    duration_minutes: int
    ratio: float
    status: ManualCellRunCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCellRunCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualCellRunCycleStatus) -> bool:
        match self.status:
            case ManualCellRunCycleStatus.NEW:
                return next_ == ManualCellRunCycleStatus.FAILED
            case ManualCellRunCycleStatus.QUEUED:
                match next_:
                    case ManualCellRunCycleStatus.DONE:
                        return True
                return False
            case ManualCellRunCycleStatus.RUNNING:
                match next_:
                    case ManualCellRunCycleStatus.DONE:
                        return True
                return False
            case ManualCellRunCycleStatus.DONE:
                return next_ == ManualCellRunCycleStatus.FAILED
        return False

    def move_to(self, next_: ManualCellRunCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cell run cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.retries) + float(self.duration_minutes), 2)

    def copy(self) -> ManualCellRunCycle:
        return ManualCellRunCycle(
            code=self.code,
            label=self.label,
            partition=self.partition,
            window_days=self.window_days,
            retries=self.retries,
            grace_days=self.grace_days,
            checksum=self.checksum,
            duration_minutes=self.duration_minutes,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_cell_run_cycle(code: str, label: str) -> ManualCellRunCycle:
    """Starts a manual cell run cycle in status new."""
    return ManualCellRunCycle(
        code=code,
        label=label,
        partition="",
        window_days=0,
        retries=0,
        grace_days=0,
        checksum="",
        duration_minutes=0,
        ratio=0.0,
        status=ManualCellRunCycleStatus.NEW,
    )


class ManualCellRunCycleStore(Protocol):
    """Keeps manual cell run cycles by code."""

    def find(self, code: str) -> ManualCellRunCycle | None: ...

    def save(self, item: ManualCellRunCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCellRunCycle]: ...


@dataclass
class MemoryManualCellRunCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCellRunCycle]
    order: list[str]

    def find(self, code: str) -> ManualCellRunCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCellRunCycle) -> None:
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

    def list(self) -> list[ManualCellRunCycle]:
        out: list[ManualCellRunCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cell_run_cycle_store() -> ManualCellRunCycleStore:
    return MemoryManualCellRunCycleStore(items={}, order=[])


@dataclass
class CachedManualCellRunCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCellRunCycleStore
    entries: dict[str, ManualCellRunCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCellRunCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCellRunCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCellRunCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCellRunCycle]:
        return self.inner.list()


def new_cached_manual_cell_run_cycle_store(
    inner: MemoryManualCellRunCycleStore,
    ttl: int,
    clock: Clock,
) -> ManualCellRunCycleStore:
    return CachedManualCellRunCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCellRunCycleQuery:
    """Selects manual cell run cycles. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCellRunCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCellRunCycle]) -> list[ManualCellRunCycle]:
        matched: list[ManualCellRunCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cell_run_cycles(
    store: ManualCellRunCycleStore,
    query: ManualCellRunCycleQuery,
) -> list[ManualCellRunCycle]:
    return query.apply(store.list())


class ManualCellRunCycleModifier(Protocol):
    """One step of the manual cell run cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCellRunCycle, value: float) -> float: ...


@dataclass
class TieredManualCellRunCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualCellRunCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualCellRunCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualCellRunCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualCellRunCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualCellRunCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualCellRunCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualCellRunCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualCellRunCycleEngine:
    """Runs the manual cell run cycle steps in order and keeps a trace of each."""

    steps: list[ManualCellRunCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualCellRunCycle) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualCellRunCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_cell_run_cycle_engine() -> ManualCellRunCycleEngine:
    return ManualCellRunCycleEngine(
        steps=[TieredManualCellRunCycleAdjuster(bounds=[967.0, 3051.0, 4439.0, 5674.0], rates=[1.15, 1.11, 0.92, 1.2]), RoundingManualCellRunCycleAdjuster(step=5.0), MinimumManualCellRunCycleAdjuster(minimum=19.9), PercentManualCellRunCycleAdjuster(percent=-10.3)],
        trace=[],
        floor=2.7,
        ceiling=6363.0,
    )


def manual_cell_run_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_manual_cell_run_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_cell_run_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74133.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74133.0:
            break
        spent += amount
        accepted += 1
    return accepted
