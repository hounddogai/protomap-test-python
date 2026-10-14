"""Primary sync run cycles: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_variance.adaptive_backfill_ledger import AdaptiveBackfillLedger
from acme_data.domains.ingestion.backfill.backfill_variance.backfill_window import backfill_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimarySyncRunCycleStatus(StrEnum):
    """Where a primary sync run cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimarySyncRunCycle:
    """One primary sync run cycle, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    null_ratio: float
    updated_at: int
    attributes: dict[str, str]
    capacity: int
    priority: int
    cost: float
    created_at: int
    ends_at: int
    status: PrimarySyncRunCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySyncRunCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimarySyncRunCycleStatus) -> bool:
        match self.status:
            case PrimarySyncRunCycleStatus.IDLE:
                return next_ == PrimarySyncRunCycleStatus.WARMING or next_ == PrimarySyncRunCycleStatus.STOPPED
            case PrimarySyncRunCycleStatus.WARMING:
                return next_ == PrimarySyncRunCycleStatus.READY
            case PrimarySyncRunCycleStatus.READY:
                return next_ == PrimarySyncRunCycleStatus.DRAINING
            case PrimarySyncRunCycleStatus.DRAINING:
                return next_ == PrimarySyncRunCycleStatus.STOPPED
        return False

    def move_to(self, next_: PrimarySyncRunCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary sync run cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.ends_at) * float(self.capacity), 2)

    def copy(self) -> PrimarySyncRunCycle:
        return PrimarySyncRunCycle(
            code=self.code,
            title=self.title,
            budget=self.budget,
            null_ratio=self.null_ratio,
            updated_at=self.updated_at,
            attributes=self.attributes,
            capacity=self.capacity,
            priority=self.priority,
            cost=self.cost,
            created_at=self.created_at,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_sync_run_cycle(code: str, title: str) -> PrimarySyncRunCycle:
    """Starts a primary sync run cycle in status idle."""
    return PrimarySyncRunCycle(
        code=code,
        title=title,
        budget=0.0,
        null_ratio=0.0,
        updated_at=0,
        attributes={},
        capacity=0,
        priority=0,
        cost=0.0,
        created_at=0,
        ends_at=0,
        status=PrimarySyncRunCycleStatus.IDLE,
    )


class PrimarySyncRunCycleStore(Protocol):
    """Keeps primary sync run cycles by code."""

    def find(self, code: str) -> PrimarySyncRunCycle | None: ...

    def save(self, item: PrimarySyncRunCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySyncRunCycle]: ...


@dataclass
class MemoryPrimarySyncRunCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySyncRunCycle]
    order: list[str]

    def find(self, code: str) -> PrimarySyncRunCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySyncRunCycle) -> None:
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

    def list(self) -> list[PrimarySyncRunCycle]:
        out: list[PrimarySyncRunCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_sync_run_cycle_store() -> PrimarySyncRunCycleStore:
    return MemoryPrimarySyncRunCycleStore(items={}, order=[])


@dataclass
class CachedPrimarySyncRunCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySyncRunCycleStore
    entries: dict[str, PrimarySyncRunCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySyncRunCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySyncRunCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySyncRunCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySyncRunCycle]:
        return self.inner.list()


def new_cached_primary_sync_run_cycle_store(
    inner: MemoryPrimarySyncRunCycleStore,
    ttl: int,
    clock: Clock,
) -> PrimarySyncRunCycleStore:
    return CachedPrimarySyncRunCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySyncRunCycleQuery:
    """Selects primary sync run cycles. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySyncRunCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySyncRunCycle]) -> list[PrimarySyncRunCycle]:
        matched: list[PrimarySyncRunCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_sync_run_cycles(
    store: PrimarySyncRunCycleStore,
    query: PrimarySyncRunCycleQuery,
) -> list[PrimarySyncRunCycle]:
    return query.apply(store.list())


class PrimarySyncRunCycleModifier(Protocol):
    """One step of the primary sync run cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySyncRunCycle, value: float) -> float: ...


@dataclass
class TitlePrimarySyncRunCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimarySyncRunCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimarySyncRunCyclePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: PrimarySyncRunCycle, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumPrimarySyncRunCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySyncRunCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimarySyncRunCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimarySyncRunCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimarySyncRunCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimarySyncRunCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimarySyncRunCycleEngine:
    """Runs the primary sync run cycle steps in order and keeps a trace of each."""

    steps: list[PrimarySyncRunCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimarySyncRunCycle) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[PrimarySyncRunCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_sync_run_cycle_engine() -> PrimarySyncRunCycleEngine:
    return PrimarySyncRunCycleEngine(
        steps=[TitlePrimarySyncRunCycleAdjuster(factors={"west": 0.82, "retail": 1.07, "central": 0.73}), PrimarySyncRunCyclePriorityOffsetAdjuster(weight=0.49), MinimumPrimarySyncRunCycleAdjuster(minimum=38.5), PercentPrimarySyncRunCycleAdjuster(percent=-21.2), RoundingPrimarySyncRunCycleAdjuster(step=0.5)],
        trace=[],
        floor=4.8,
        ceiling=54072.2,
    )


def primary_sync_run_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_primary_sync_run_cycle(score: float) -> str:
    """Names the band a primary sync run cycle score falls in."""
    if score < 4.1:
        return "ok"
    if score < 63.4:
        return "low"
    return "minimal"


def probe_primary_sync_run_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-sync-run-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_backfill_ledgers_for_cycle(items: list[AdaptiveBackfillLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_primary_sync_run_cycles_from_ledger(items: list[AdaptiveBackfillLedger]) -> list[PrimarySyncRunCycle]:
    out: list[PrimarySyncRunCycle] = []
    for item in items:
        derived = new_primary_sync_run_cycle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_primary_sync_run_cycle(item: PrimarySyncRunCycle) -> str:
    return backfill_window_bucket(item.projected_load())
