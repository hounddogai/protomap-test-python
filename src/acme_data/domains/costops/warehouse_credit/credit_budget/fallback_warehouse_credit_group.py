"""Fallback warehouse credit groups: the record, its stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.forecast.chargeback_digest import chargeback_digest_weight
from acme_data.domains.costops.chargeback.forecast.scheduled_chargeback_forecast import ScheduledChargebackForecast
from acme_data.domains.costops.query_cost.cost_override.batched_query_cost_variance import (
    batched_query_cost_variance_weight,
)
from acme_data.domains.costops.query_cost.cost_override.query_cost_segment import QueryCostSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class FallbackWarehouseCreditGroupStatus(StrEnum):
    """Where a fallback warehouse credit group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackWarehouseCreditGroup:
    """A fallback warehouse credit group. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    approved: bool
    ends_at: int
    source: str
    updated_at: int
    capacity: int
    status: FallbackWarehouseCreditGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackWarehouseCreditGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackWarehouseCreditGroupStatus) -> bool:
        match self.status:
            case FallbackWarehouseCreditGroupStatus.REQUESTED:
                return next_ == FallbackWarehouseCreditGroupStatus.GRANTED or next_ == FallbackWarehouseCreditGroupStatus.REVOKED
            case FallbackWarehouseCreditGroupStatus.GRANTED:
                match next_:
                    case FallbackWarehouseCreditGroupStatus.REVOKED:
                        return True
                return False
            case FallbackWarehouseCreditGroupStatus.REVOKED:
                return next_ == FallbackWarehouseCreditGroupStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackWarehouseCreditGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback warehouse credit group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'fallback warehouse credit group'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.capacity) + float(self.ends_at), 2)

    def copy(self) -> FallbackWarehouseCreditGroup:
        return FallbackWarehouseCreditGroup(
            code=self.code,
            name=self.name,
            description=self.description,
            approved=self.approved,
            ends_at=self.ends_at,
            source=self.source,
            updated_at=self.updated_at,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_warehouse_credit_group(code: str, name: str) -> FallbackWarehouseCreditGroup:
    """Starts a fallback warehouse credit group in status requested."""
    return FallbackWarehouseCreditGroup(
        code=code,
        name=name,
        description="",
        approved=False,
        ends_at=0,
        source="",
        updated_at=0,
        capacity=0,
        status=FallbackWarehouseCreditGroupStatus.REQUESTED,
    )


class FallbackWarehouseCreditGroupStore(Protocol):
    """Keeps fallback warehouse credit groups by code."""

    def find(self, code: str) -> FallbackWarehouseCreditGroup | None: ...

    def save(self, item: FallbackWarehouseCreditGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackWarehouseCreditGroup]: ...


@dataclass
class MemoryFallbackWarehouseCreditGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackWarehouseCreditGroup]
    order: list[str]

    def find(self, code: str) -> FallbackWarehouseCreditGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackWarehouseCreditGroup) -> None:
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

    def list(self) -> list[FallbackWarehouseCreditGroup]:
        out: list[FallbackWarehouseCreditGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_warehouse_credit_group_store() -> FallbackWarehouseCreditGroupStore:
    return MemoryFallbackWarehouseCreditGroupStore(items={}, order=[])


@dataclass
class CachedFallbackWarehouseCreditGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackWarehouseCreditGroupStore
    entries: dict[str, FallbackWarehouseCreditGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackWarehouseCreditGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackWarehouseCreditGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackWarehouseCreditGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackWarehouseCreditGroup]:
        return self.inner.list()


def new_cached_fallback_warehouse_credit_group_store(
    inner: MemoryFallbackWarehouseCreditGroupStore,
    ttl: int,
    clock: Clock,
) -> FallbackWarehouseCreditGroupStore:
    return CachedFallbackWarehouseCreditGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackWarehouseCreditGroupQuery:
    """Selects fallback warehouse credit groups. Empty fields match all."""

    source: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackWarehouseCreditGroup) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackWarehouseCreditGroup]) -> list[FallbackWarehouseCreditGroup]:
        matched: list[FallbackWarehouseCreditGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_warehouse_credit_groups(
    store: FallbackWarehouseCreditGroupStore,
    query: FallbackWarehouseCreditGroupQuery,
) -> list[FallbackWarehouseCreditGroup]:
    return query.apply(store.list())


class FallbackWarehouseCreditGroupFactor(Protocol):
    """One step of the fallback warehouse credit group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackWarehouseCreditGroup, value: float) -> float: ...


@dataclass
class FlaggedFallbackWarehouseCreditGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackWarehouseCreditGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceFallbackWarehouseCreditGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: FallbackWarehouseCreditGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFallbackWarehouseCreditGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackWarehouseCreditGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackWarehouseCreditGroupEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: FallbackWarehouseCreditGroup, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class FallbackWarehouseCreditGroupEngine:
    """Runs the fallback warehouse credit group steps in order and keeps a trace of each."""

    steps: list[FallbackWarehouseCreditGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackWarehouseCreditGroup) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackWarehouseCreditGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_warehouse_credit_group_engine(flags: Registry) -> FallbackWarehouseCreditGroupEngine:
    return FallbackWarehouseCreditGroupEngine(
        steps=[FlaggedFallbackWarehouseCreditGroupAdjuster(flags=flags, flag="fallback-warehouse-credit-group-adaptive", percent=-2.3), SourceFallbackWarehouseCreditGroupAdjuster(factors={"south": 1.37}), MinimumFallbackWarehouseCreditGroupAdjuster(minimum=22.3), FallbackWarehouseCreditGroupEndsAtOffsetAdjuster(weight=0.02)],
        trace=[],
        floor=1.3,
        ceiling=29444.2,
    )


def fallback_warehouse_credit_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def fallback_warehouse_credit_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_query_cost_segments_for_group(items: list[QueryCostSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_fallback_warehouse_credit_groups_from_segment(
    items: list[QueryCostSegment],
) -> list[FallbackWarehouseCreditGroup]:
    out: list[FallbackWarehouseCreditGroup] = []
    for item in items:
        derived = new_fallback_warehouse_credit_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_fallback_warehouse_credit_group(item: FallbackWarehouseCreditGroup) -> float:
    return batched_query_cost_variance_weight(9, True)


def summarize_scheduled_chargeback_forecasts_for_group(
    items: list[ScheduledChargebackForecast],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_fallback_warehouse_credit_groups_from_forecast(
    items: list[ScheduledChargebackForecast],
) -> list[FallbackWarehouseCreditGroup]:
    out: list[FallbackWarehouseCreditGroup] = []
    for item in items:
        derived = new_fallback_warehouse_credit_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_fallback_warehouse_credit_group(item: FallbackWarehouseCreditGroup) -> float:
    return chargeback_digest_weight(7, True)
