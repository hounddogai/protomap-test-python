"""Partition plan cycles: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.threshold.consumer_lag_budget import ConsumerLagBudget
from acme_data.domains.streaming.consumer_lag.threshold.consumer_lag_threshold import consumer_lag_threshold_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PartitionPlanCycleStatus(StrEnum):
    """Where a partition plan cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PartitionPlanCycle:
    """One partition plan cycle, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    priority: int
    channel: str
    feature_name: str
    segment: str
    model_id: str
    schema_version: int
    margin: float
    notes: str
    status: PartitionPlanCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanCycleStatus) -> bool:
        match self.status:
            case PartitionPlanCycleStatus.REQUESTED:
                match next_:
                    case PartitionPlanCycleStatus.GRANTED | PartitionPlanCycleStatus.REVOKED:
                        return True
                return False
            case PartitionPlanCycleStatus.GRANTED:
                return next_ == PartitionPlanCycleStatus.REVOKED
            case PartitionPlanCycleStatus.REVOKED:
                match next_:
                    case PartitionPlanCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.margin - float(self.priority), 2)

    def copy(self) -> PartitionPlanCycle:
        return PartitionPlanCycle(
            code=self.code,
            name=self.name,
            limit=self.limit,
            priority=self.priority,
            channel=self.channel,
            feature_name=self.feature_name,
            segment=self.segment,
            model_id=self.model_id,
            schema_version=self.schema_version,
            margin=self.margin,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_partition_plan_cycle(code: str, name: str) -> PartitionPlanCycle:
    """Starts a partition plan cycle in status requested."""
    return PartitionPlanCycle(
        code=code,
        name=name,
        limit=0,
        priority=0,
        channel="",
        feature_name="",
        segment="",
        model_id="",
        schema_version=0,
        margin=0.0,
        notes="",
        status=PartitionPlanCycleStatus.REQUESTED,
    )


class PartitionPlanCycleStore(Protocol):
    """Keeps partition plan cycles by code."""

    def find(self, code: str) -> PartitionPlanCycle | None: ...

    def save(self, item: PartitionPlanCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanCycle]: ...


@dataclass
class MemoryPartitionPlanCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanCycle]
    order: list[str]

    def find(self, code: str) -> PartitionPlanCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanCycle) -> None:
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

    def list(self) -> list[PartitionPlanCycle]:
        out: list[PartitionPlanCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_cycle_store() -> PartitionPlanCycleStore:
    return MemoryPartitionPlanCycleStore(items={}, order=[])


@dataclass
class CachedPartitionPlanCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanCycleStore
    entries: dict[str, PartitionPlanCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanCycle]:
        return self.inner.list()


def new_cached_partition_plan_cycle_store(
    inner: MemoryPartitionPlanCycleStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanCycleStore:
    return CachedPartitionPlanCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanCycleQuery:
    """Selects partition plan cycles. Empty fields match all."""

    channel: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanCycle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanCycle]) -> list[PartitionPlanCycle]:
        matched: list[PartitionPlanCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_cycles(
    store: PartitionPlanCycleStore,
    query: PartitionPlanCycleQuery,
) -> list[PartitionPlanCycle]:
    return query.apply(store.list())


class PartitionPlanCycleAdjuster(Protocol):
    """One step of the partition plan cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanCycle, value: float) -> float: ...


@dataclass
class CapPartitionPlanCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPartitionPlanCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPartitionPlanCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelPartitionPlanCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PartitionPlanCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PartitionPlanCycleEngine:
    """Runs the partition plan cycle steps in order and keeps a trace of each."""

    steps: list[PartitionPlanCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanCycle) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_cycle_engine() -> PartitionPlanCycleEngine:
    return PartitionPlanCycleEngine(
        steps=[CapPartitionPlanCycleAdjuster(cap=18634.0), TieredPartitionPlanCycleAdjuster(bounds=[3143.0, 3826.0, 9045.0], rates=[0.82, 0.89, 1.09]), PercentPartitionPlanCycleAdjuster(percent=17.8), ChannelPartitionPlanCycleAdjuster(factors={"central": 1.24, "retail": 1.07})],
        trace=[],
        floor=3.5,
        ceiling=43715.7,
    )


def merge_partition_plan_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def partition_plan_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_partition_plan_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_consumer_lag_budgets_for_cycle(items: list[ConsumerLagBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_partition_plan_cycles_from_budget(items: list[ConsumerLagBudget]) -> list[PartitionPlanCycle]:
    out: list[PartitionPlanCycle] = []
    for item in items:
        derived = new_partition_plan_cycle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_partition_plan_cycle(item: PartitionPlanCycle) -> str:
    return consumer_lag_threshold_bucket(item.weighted_exposure())
