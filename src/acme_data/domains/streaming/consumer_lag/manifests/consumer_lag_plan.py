"""Consumer lag plans: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.budget.partition_plan_metric import partition_plan_metric_weight
from acme_data.domains.streaming.partition_plan.budget.regional_partition_plan_budget import (
    RegionalPartitionPlanBudget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ConsumerLagPlanStatus(StrEnum):
    """Where a consumer lag plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsumerLagPlan:
    """One consumer lag plan, with what the planners need to act on it."""

    code: str
    name: str
    approved: bool
    grace_days: int
    updated_at: int
    archived: bool
    ratio: float
    score: float
    revision: int
    active: bool
    column: str
    status: ConsumerLagPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagPlanStatus) -> bool:
        match self.status:
            case ConsumerLagPlanStatus.IDLE:
                match next_:
                    case ConsumerLagPlanStatus.WARMING:
                        return True
                return False
            case ConsumerLagPlanStatus.WARMING:
                return next_ == ConsumerLagPlanStatus.READY
            case ConsumerLagPlanStatus.READY:
                match next_:
                    case ConsumerLagPlanStatus.DRAINING | ConsumerLagPlanStatus.STOPPED:
                        return True
                return False
            case ConsumerLagPlanStatus.DRAINING:
                return next_ == ConsumerLagPlanStatus.STOPPED
        return False

    def move_to(self, next_: ConsumerLagPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(float(self.updated_at) - float(self.grace_days), 2)

    def copy(self) -> ConsumerLagPlan:
        return ConsumerLagPlan(
            code=self.code,
            name=self.name,
            approved=self.approved,
            grace_days=self.grace_days,
            updated_at=self.updated_at,
            archived=self.archived,
            ratio=self.ratio,
            score=self.score,
            revision=self.revision,
            active=self.active,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consumer_lag_plan(code: str, name: str) -> ConsumerLagPlan:
    """Starts a consumer lag plan in status idle."""
    return ConsumerLagPlan(
        code=code,
        name=name,
        approved=False,
        grace_days=0,
        updated_at=0,
        archived=False,
        ratio=0.0,
        score=0.0,
        revision=0,
        active=False,
        column="",
        status=ConsumerLagPlanStatus.IDLE,
    )


class ConsumerLagPlanStore(Protocol):
    """Keeps consumer lag plans by code."""

    def find(self, code: str) -> ConsumerLagPlan | None: ...

    def save(self, item: ConsumerLagPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagPlan]: ...


@dataclass
class MemoryConsumerLagPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagPlan]
    order: list[str]

    def find(self, code: str) -> ConsumerLagPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagPlan) -> None:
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

    def list(self) -> list[ConsumerLagPlan]:
        out: list[ConsumerLagPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_plan_store() -> ConsumerLagPlanStore:
    return MemoryConsumerLagPlanStore(items={}, order=[])


@dataclass
class CachedConsumerLagPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagPlanStore
    entries: dict[str, ConsumerLagPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagPlan]:
        return self.inner.list()


def new_cached_consumer_lag_plan_store(
    inner: MemoryConsumerLagPlanStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagPlanStore:
    return CachedConsumerLagPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagPlanQuery:
    """Selects consumer lag plans. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagPlan]) -> list[ConsumerLagPlan]:
        matched: list[ConsumerLagPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_plans(store: ConsumerLagPlanStore, query: ConsumerLagPlanQuery) -> list[ConsumerLagPlan]:
    return query.apply(store.list())


class ConsumerLagPlanStep(Protocol):
    """One step of the consumer lag plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagPlan, value: float) -> float: ...


@dataclass
class CapConsumerLagPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameConsumerLagPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ConsumerLagPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumConsumerLagPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConsumerLagPlanRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ConsumerLagPlan, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class ConsumerLagPlanEngine:
    """Runs the consumer lag plan steps in order and keeps a trace of each."""

    steps: list[ConsumerLagPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsumerLagPlan) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ConsumerLagPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consumer_lag_plan_engine() -> ConsumerLagPlanEngine:
    return ConsumerLagPlanEngine(
        steps=[CapConsumerLagPlanAdjuster(cap=36353.0), NameConsumerLagPlanAdjuster(factors={"central": 0.97, "east": 1.31, "north": 1.1}), MinimumConsumerLagPlanAdjuster(minimum=16.7), ConsumerLagPlanRatioOffsetAdjuster(weight=0.53)],
        trace=[],
        floor=4.6,
        ceiling=19210.0,
    )


def consumer_lag_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_consumer_lag_plan(score: float) -> str:
    """Names the band a consumer lag plan score falls in."""
    if score < 16.9:
        return "high"
    if score < 62.0:
        return "medium"
    return "critical"


def summarize_regional_partition_plan_budgets_for_plan(
    items: list[RegionalPartitionPlanBudget],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_consumer_lag_plans_from_budget(items: list[RegionalPartitionPlanBudget]) -> list[ConsumerLagPlan]:
    out: list[ConsumerLagPlan] = []
    for item in items:
        derived = new_consumer_lag_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_consumer_lag_plan(item: ConsumerLagPlan) -> float:
    return partition_plan_metric_weight(5, True)
