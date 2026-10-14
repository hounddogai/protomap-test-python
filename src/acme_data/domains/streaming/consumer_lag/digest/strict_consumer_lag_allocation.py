"""Strict consumer lag allocations: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictConsumerLagAllocationStatus(StrEnum):
    """Where a strict consumer lag allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictConsumerLagAllocation:
    """The record of a strict consumer lag allocation and its current status."""

    code: str
    name: str
    active: bool
    reviewer: str
    tags: list[str]
    label: str
    amount: float
    status: StrictConsumerLagAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsumerLagAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictConsumerLagAllocationStatus) -> bool:
        match self.status:
            case StrictConsumerLagAllocationStatus.CREATED:
                match next_:
                    case StrictConsumerLagAllocationStatus.PUBLISHED:
                        return True
                return False
            case StrictConsumerLagAllocationStatus.VALIDATED:
                return next_ == StrictConsumerLagAllocationStatus.PUBLISHED
            case StrictConsumerLagAllocationStatus.PUBLISHED:
                match next_:
                    case StrictConsumerLagAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConsumerLagAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consumer lag allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> StrictConsumerLagAllocation:
        return StrictConsumerLagAllocation(
            code=self.code,
            name=self.name,
            active=self.active,
            reviewer=self.reviewer,
            tags=self.tags,
            label=self.label,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_consumer_lag_allocation(code: str, name: str) -> StrictConsumerLagAllocation:
    """Starts a strict consumer lag allocation in status created."""
    return StrictConsumerLagAllocation(
        code=code,
        name=name,
        active=False,
        reviewer="",
        tags=[],
        label="",
        amount=0.0,
        status=StrictConsumerLagAllocationStatus.CREATED,
    )


class StrictConsumerLagAllocationStore(Protocol):
    """Keeps strict consumer lag allocations by code."""

    def find(self, code: str) -> StrictConsumerLagAllocation | None: ...

    def save(self, item: StrictConsumerLagAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConsumerLagAllocation]: ...


@dataclass
class MemoryStrictConsumerLagAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConsumerLagAllocation]
    order: list[str]

    def find(self, code: str) -> StrictConsumerLagAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConsumerLagAllocation) -> None:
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

    def list(self) -> list[StrictConsumerLagAllocation]:
        out: list[StrictConsumerLagAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_consumer_lag_allocation_store() -> StrictConsumerLagAllocationStore:
    return MemoryStrictConsumerLagAllocationStore(items={}, order=[])


@dataclass
class CachedStrictConsumerLagAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConsumerLagAllocationStore
    entries: dict[str, StrictConsumerLagAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConsumerLagAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConsumerLagAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConsumerLagAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConsumerLagAllocation]:
        return self.inner.list()


def new_cached_strict_consumer_lag_allocation_store(
    inner: MemoryStrictConsumerLagAllocationStore,
    ttl: int,
    clock: Clock,
) -> StrictConsumerLagAllocationStore:
    return CachedStrictConsumerLagAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConsumerLagAllocationQuery:
    """Selects strict consumer lag allocations. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConsumerLagAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConsumerLagAllocation]) -> list[StrictConsumerLagAllocation]:
        matched: list[StrictConsumerLagAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_consumer_lag_allocations(
    store: StrictConsumerLagAllocationStore,
    query: StrictConsumerLagAllocationQuery,
) -> list[StrictConsumerLagAllocation]:
    return query.apply(store.list())


class StrictConsumerLagAllocationStep(Protocol):
    """One step of the strict consumer lag allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConsumerLagAllocation, value: float) -> float: ...


@dataclass
class MinimumStrictConsumerLagAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictConsumerLagAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictConsumerLagAllocationAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: StrictConsumerLagAllocation, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class TieredStrictConsumerLagAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictConsumerLagAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictConsumerLagAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictConsumerLagAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictConsumerLagAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictConsumerLagAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameStrictConsumerLagAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictConsumerLagAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictConsumerLagAllocationEngine:
    """Runs the strict consumer lag allocation steps in order and keeps a trace of each."""

    steps: list[StrictConsumerLagAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictConsumerLagAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictConsumerLagAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_consumer_lag_allocation_engine(flags: Registry) -> StrictConsumerLagAllocationEngine:
    return StrictConsumerLagAllocationEngine(
        steps=[MinimumStrictConsumerLagAllocationAdjuster(minimum=13.9), StrictConsumerLagAllocationAmountOffsetAdjuster(weight=1.41), TieredStrictConsumerLagAllocationAdjuster(bounds=[5660.0, 9421.0], rates=[0.85, 1.17]), RoundingStrictConsumerLagAllocationAdjuster(step=0.25), FlaggedStrictConsumerLagAllocationAdjuster(flags=flags, flag="strict-consumer-lag-allocation-tiered", percent=-7.4), NameStrictConsumerLagAllocationAdjuster(factors={"south": 1.29, "east": 1.04})],
        trace=[],
        floor=0.2,
        ceiling=33529.0,
    )


def probe_strict_consumer_lag_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-consumer-lag-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_consumer_lag_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def strict_consumer_lag_allocation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
