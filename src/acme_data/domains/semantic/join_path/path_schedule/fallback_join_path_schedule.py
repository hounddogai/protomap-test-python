"""Fallback join path schedules: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.reservation.query_plan_milestone import classify_query_plan_milestone
from acme_data.domains.semantic.query_plan.reservation.regional_query_plan_policy import RegionalQueryPlanPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackJoinPathScheduleStatus(StrEnum):
    """Where a fallback join path schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackJoinPathSchedule:
    """A fallback join path schedule as the join path team keeps it."""

    code: str
    name: str
    rate: float
    revision: int
    attempts: int
    column: str
    pinned: bool
    created_at: int
    cost: float
    priority: int
    category: str
    status: FallbackJoinPathScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackJoinPathScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackJoinPathScheduleStatus) -> bool:
        match self.status:
            case FallbackJoinPathScheduleStatus.NEW:
                match next_:
                    case FallbackJoinPathScheduleStatus.FAILED:
                        return True
                return False
            case FallbackJoinPathScheduleStatus.QUEUED:
                match next_:
                    case FallbackJoinPathScheduleStatus.RUNNING | FallbackJoinPathScheduleStatus.FAILED:
                        return True
                return False
            case FallbackJoinPathScheduleStatus.RUNNING:
                match next_:
                    case FallbackJoinPathScheduleStatus.DONE | FallbackJoinPathScheduleStatus.FAILED:
                        return True
                return False
            case FallbackJoinPathScheduleStatus.DONE:
                return next_ == FallbackJoinPathScheduleStatus.FAILED
        return False

    def move_to(self, next_: FallbackJoinPathScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback join path schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(self.cost + float(self.attempts), 2)

    def copy(self) -> FallbackJoinPathSchedule:
        return FallbackJoinPathSchedule(
            code=self.code,
            name=self.name,
            rate=self.rate,
            revision=self.revision,
            attempts=self.attempts,
            column=self.column,
            pinned=self.pinned,
            created_at=self.created_at,
            cost=self.cost,
            priority=self.priority,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_join_path_schedule(code: str, name: str) -> FallbackJoinPathSchedule:
    """Starts a fallback join path schedule in status new."""
    return FallbackJoinPathSchedule(
        code=code,
        name=name,
        rate=0.0,
        revision=0,
        attempts=0,
        column="",
        pinned=False,
        created_at=0,
        cost=0.0,
        priority=0,
        category="",
        status=FallbackJoinPathScheduleStatus.NEW,
    )


class FallbackJoinPathScheduleStore(Protocol):
    """Keeps fallback join path schedules by code."""

    def find(self, code: str) -> FallbackJoinPathSchedule | None: ...

    def save(self, item: FallbackJoinPathSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackJoinPathSchedule]: ...


@dataclass
class MemoryFallbackJoinPathScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackJoinPathSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackJoinPathSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackJoinPathSchedule) -> None:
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

    def list(self) -> list[FallbackJoinPathSchedule]:
        out: list[FallbackJoinPathSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_join_path_schedule_store() -> FallbackJoinPathScheduleStore:
    return MemoryFallbackJoinPathScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackJoinPathScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackJoinPathScheduleStore
    entries: dict[str, FallbackJoinPathSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackJoinPathSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackJoinPathSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackJoinPathSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackJoinPathSchedule]:
        return self.inner.list()


def new_cached_fallback_join_path_schedule_store(
    inner: MemoryFallbackJoinPathScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackJoinPathScheduleStore:
    return CachedFallbackJoinPathScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackJoinPathScheduleQuery:
    """Selects fallback join path schedules. Empty fields match all."""

    category: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackJoinPathSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackJoinPathSchedule]) -> list[FallbackJoinPathSchedule]:
        matched: list[FallbackJoinPathSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_join_path_schedules(
    store: FallbackJoinPathScheduleStore,
    query: FallbackJoinPathScheduleQuery,
) -> list[FallbackJoinPathSchedule]:
    return query.apply(store.list())


class FallbackJoinPathScheduleModifier(Protocol):
    """One step of the fallback join path schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackJoinPathSchedule, value: float) -> float: ...


@dataclass
class FallbackJoinPathScheduleRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: FallbackJoinPathSchedule, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CategoryFallbackJoinPathScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: FallbackJoinPathSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackJoinPathScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackJoinPathSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackJoinPathScheduleEngine:
    """Runs the fallback join path schedule steps in order and keeps a trace of each."""

    steps: list[FallbackJoinPathScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackJoinPathSchedule) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[FallbackJoinPathSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_join_path_schedule_engine() -> FallbackJoinPathScheduleEngine:
    return FallbackJoinPathScheduleEngine(
        steps=[FallbackJoinPathScheduleRevisionOffsetAdjuster(weight=1.21), CategoryFallbackJoinPathScheduleAdjuster(factors={"online": 1.29, "central": 1.0}), TieredFallbackJoinPathScheduleAdjuster(bounds=[6623.0, 8803.0, 9018.0], rates=[0.88, 0.95, 1.17])],
        trace=[],
        floor=3.7,
        ceiling=77737.8,
    )


def probe_fallback_join_path_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-join-path-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_join_path_schedule(score: float) -> str:
    """Names the band a fallback join path schedule score falls in."""
    if score < 3.5:
        return "low"
    if score < 4.4:
        return "watch"
    if score < 39.7:
        return "critical"
    return "ok"


def merge_fallback_join_path_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_fallback_join_path_schedule_code(code: str) -> str:
    """Puts a fallback join path schedule code in its canonical FJPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FJPS-"):
        return clean
    return f"FJPS-{clean.replace(' ', '-')}"


def summarize_regional_query_plan_policies_for_schedule(items: list[RegionalQueryPlanPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_join_path_schedules_from_policy(
    items: list[RegionalQueryPlanPolicy],
) -> list[FallbackJoinPathSchedule]:
    out: list[FallbackJoinPathSchedule] = []
    for item in items:
        derived = new_fallback_join_path_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_fallback_join_path_schedule(item: FallbackJoinPathSchedule) -> str:
    return classify_query_plan_milestone(item.weighted_exposure())
