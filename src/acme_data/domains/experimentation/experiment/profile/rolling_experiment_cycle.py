"""Rolling experiment cycles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RollingExperimentCycleStatus(StrEnum):
    """Where a rolling experiment cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingExperimentCycle:
    """One rolling experiment cycle, with what the planners need to act on it."""

    code: str
    name: str
    notes: str
    batch_size: int
    unit: str
    status: RollingExperimentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExperimentCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingExperimentCycleStatus) -> bool:
        match self.status:
            case RollingExperimentCycleStatus.NEW:
                match next_:
                    case RollingExperimentCycleStatus.RUNNING | RollingExperimentCycleStatus.FAILED:
                        return True
                return False
            case RollingExperimentCycleStatus.QUEUED:
                match next_:
                    case RollingExperimentCycleStatus.FAILED:
                        return True
                return False
            case RollingExperimentCycleStatus.RUNNING:
                return next_ == RollingExperimentCycleStatus.FAILED
            case RollingExperimentCycleStatus.DONE:
                match next_:
                    case RollingExperimentCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingExperimentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling experiment cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> RollingExperimentCycle:
        return RollingExperimentCycle(
            code=self.code,
            name=self.name,
            notes=self.notes,
            batch_size=self.batch_size,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_experiment_cycle(code: str, name: str) -> RollingExperimentCycle:
    """Starts a rolling experiment cycle in status new."""
    return RollingExperimentCycle(
        code=code,
        name=name,
        notes="",
        batch_size=0,
        unit="",
        status=RollingExperimentCycleStatus.NEW,
    )


class RollingExperimentCycleStore(Protocol):
    """Keeps rolling experiment cycles by code."""

    def find(self, code: str) -> RollingExperimentCycle | None: ...

    def save(self, item: RollingExperimentCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingExperimentCycle]: ...


@dataclass
class MemoryRollingExperimentCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingExperimentCycle]
    order: list[str]

    def find(self, code: str) -> RollingExperimentCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingExperimentCycle) -> None:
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

    def list(self) -> list[RollingExperimentCycle]:
        out: list[RollingExperimentCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_experiment_cycle_store() -> RollingExperimentCycleStore:
    return MemoryRollingExperimentCycleStore(items={}, order=[])


@dataclass
class CachedRollingExperimentCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingExperimentCycleStore
    entries: dict[str, RollingExperimentCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingExperimentCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingExperimentCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingExperimentCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingExperimentCycle]:
        return self.inner.list()


def new_cached_rolling_experiment_cycle_store(
    inner: MemoryRollingExperimentCycleStore,
    ttl: int,
    clock: Clock,
) -> RollingExperimentCycleStore:
    return CachedRollingExperimentCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingExperimentCycleQuery:
    """Selects rolling experiment cycles. Empty fields match all."""

    unit: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingExperimentCycle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingExperimentCycle]) -> list[RollingExperimentCycle]:
        matched: list[RollingExperimentCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_experiment_cycles(
    store: RollingExperimentCycleStore,
    query: RollingExperimentCycleQuery,
) -> list[RollingExperimentCycle]:
    return query.apply(store.list())


class RollingExperimentCycleFactor(Protocol):
    """One step of the rolling experiment cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExperimentCycle, value: float) -> float: ...


@dataclass
class FlaggedRollingExperimentCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingExperimentCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingExperimentCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingExperimentCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollingExperimentCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingExperimentCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingExperimentCycleEngine:
    """Runs the rolling experiment cycle steps in order and keeps a trace of each."""

    steps: list[RollingExperimentCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingExperimentCycle) -> float:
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

    def evaluate_all(self, items: list[RollingExperimentCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_experiment_cycle_engine(flags: Registry) -> RollingExperimentCycleEngine:
    return RollingExperimentCycleEngine(
        steps=[FlaggedRollingExperimentCycleAdjuster(flags=flags, flag="rolling-experiment-cycle-regional", percent=-2.5), TieredRollingExperimentCycleAdjuster(bounds=[6451.0, 7702.0], rates=[0.86, 0.88]), CapRollingExperimentCycleAdjuster(cap=11540.0)],
        trace=[],
        floor=4.9,
        ceiling=54169.4,
    )


@dataclass
class RollingExperimentCycleView:
    """How screens and exports show a rolling experiment cycle."""

    code: str
    name: str
    notes: str
    batch_size: str
    unit: str
    status_label: str


def to_rolling_experiment_cycle_view(item: RollingExperimentCycle) -> RollingExperimentCycleView:
    return RollingExperimentCycleView(
        code=item.code,
        name=item.name,
        notes=item.notes,
        batch_size=str(item.batch_size),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_experiment_cycle_views(items: list[RollingExperimentCycle]) -> list[RollingExperimentCycleView]:
    views: list[RollingExperimentCycleView] = []
    for item in items:
        views.append(to_rolling_experiment_cycle_view(item))
    return views


def sum_rolling_experiment_cycle_view(view: RollingExperimentCycleView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


def rolling_experiment_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_rolling_experiment_cycle(score: float) -> str:
    """Names the band a rolling experiment cycle score falls in."""
    if score < 38.1:
        return "high"
    if score < 77.2:
        return "elevated"
    if score < 85.5:
        return "low"
    return "watch"


def rolling_experiment_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_rolling_experiment_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
