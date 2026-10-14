"""Expectation cycles: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExpectationCycleStatus(StrEnum):
    """Where a expectation cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExpectationCycle:
    """A expectation cycle. Its code is unique within a tenant."""

    code: str
    label: str
    threshold: float
    description: str
    capacity: int
    partition: str
    dataset_id: str
    batch_size: int
    job_id: str
    column: str
    status: ExpectationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExpectationCycleStatus) -> bool:
        match self.status:
            case ExpectationCycleStatus.NEW:
                return next_ == ExpectationCycleStatus.RUNNING
            case ExpectationCycleStatus.QUEUED:
                match next_:
                    case ExpectationCycleStatus.DONE:
                        return True
                return False
            case ExpectationCycleStatus.RUNNING:
                return next_ == ExpectationCycleStatus.DONE or next_ == ExpectationCycleStatus.FAILED
            case ExpectationCycleStatus.DONE:
                return next_ == ExpectationCycleStatus.FAILED
        return False

    def move_to(self, next_: ExpectationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.capacity) - self.threshold, 2)

    def copy(self) -> ExpectationCycle:
        return ExpectationCycle(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            description=self.description,
            capacity=self.capacity,
            partition=self.partition,
            dataset_id=self.dataset_id,
            batch_size=self.batch_size,
            job_id=self.job_id,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_expectation_cycle(code: str, label: str) -> ExpectationCycle:
    """Starts a expectation cycle in status new."""
    return ExpectationCycle(
        code=code,
        label=label,
        threshold=0.0,
        description="",
        capacity=0,
        partition="",
        dataset_id="",
        batch_size=0,
        job_id="",
        column="",
        status=ExpectationCycleStatus.NEW,
    )


class ExpectationCycleStore(Protocol):
    """Keeps expectation cycles by code."""

    def find(self, code: str) -> ExpectationCycle | None: ...

    def save(self, item: ExpectationCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationCycle]: ...


@dataclass
class MemoryExpectationCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationCycle]
    order: list[str]

    def find(self, code: str) -> ExpectationCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationCycle) -> None:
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

    def list(self) -> list[ExpectationCycle]:
        out: list[ExpectationCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_cycle_store() -> ExpectationCycleStore:
    return MemoryExpectationCycleStore(items={}, order=[])


@dataclass
class CachedExpectationCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationCycleStore
    entries: dict[str, ExpectationCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationCycle]:
        return self.inner.list()


def new_cached_expectation_cycle_store(
    inner: MemoryExpectationCycleStore,
    ttl: int,
    clock: Clock,
) -> ExpectationCycleStore:
    return CachedExpectationCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExpectationCycleQuery:
    """Selects expectation cycles. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationCycle]) -> list[ExpectationCycle]:
        matched: list[ExpectationCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_cycles(store: ExpectationCycleStore, query: ExpectationCycleQuery) -> list[ExpectationCycle]:
    return query.apply(store.list())


class ExpectationCycleModifier(Protocol):
    """One step of the expectation cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationCycle, value: float) -> float: ...


@dataclass
class TieredExpectationCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExpectationCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelExpectationCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExpectationCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExpectationCycleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ExpectationCycle, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class ExpectationCycleEngine:
    """Runs the expectation cycle steps in order and keeps a trace of each."""

    steps: list[ExpectationCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationCycle) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ExpectationCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_cycle_engine() -> ExpectationCycleEngine:
    return ExpectationCycleEngine(
        steps=[TieredExpectationCycleAdjuster(bounds=[645.0, 5225.0, 9671.0], rates=[1.08, 0.9, 0.94]), LabelExpectationCycleAdjuster(factors={"retail": 1.05, "central": 1.01, "south": 0.87}), ExpectationCycleThresholdOffsetAdjuster(weight=1.13)],
        trace=[],
        floor=4.6,
        ceiling=28709.2,
    )


@dataclass
class ExpectationCycleView:
    """How screens and exports show a expectation cycle."""

    code: str
    label: str
    threshold: str
    description: str
    capacity_text: str
    partition_text: str
    dataset_id_text: str
    batch_size_text: str
    job_id: str
    column: str
    status_label: str


def to_expectation_cycle_view(item: ExpectationCycle) -> ExpectationCycleView:
    return ExpectationCycleView(
        code=item.code,
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        description=item.description,
        capacity_text=str(item.capacity),
        partition_text=item.partition,
        dataset_id_text=item.dataset_id,
        batch_size_text=str(item.batch_size),
        job_id=item.job_id,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_expectation_cycle_views(items: list[ExpectationCycle]) -> list[ExpectationCycleView]:
    views: list[ExpectationCycleView] = []
    for item in items:
        views.append(to_expectation_cycle_view(item))
    return views


def sum_expectation_cycle_view(view: ExpectationCycleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_capacity = int(view.capacity_text)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_threshold + float(parsed_capacity) + float(parsed_batch_size)


def probe_expectation_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("expectation-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def expectation_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75486.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75486.0:
            break
        spent += amount
        accepted += 1
    return accepted
