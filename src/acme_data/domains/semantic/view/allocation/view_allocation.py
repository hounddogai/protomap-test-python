"""View allocations: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.rule.dimension_group import DimensionGroup
from acme_data.domains.semantic.dimension.rule.pending_dimension_variance import pending_dimension_variance_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ViewAllocationStatus(StrEnum):
    """Where a view allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ViewAllocation:
    """One view allocation, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    grace_days: int
    active: bool
    weight: float
    locale: str
    threshold: float
    reviewer: str
    status: ViewAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ViewAllocationStatus) -> bool:
        match self.status:
            case ViewAllocationStatus.CREATED:
                match next_:
                    case ViewAllocationStatus.VALIDATED:
                        return True
                return False
            case ViewAllocationStatus.VALIDATED:
                return next_ == ViewAllocationStatus.PUBLISHED or next_ == ViewAllocationStatus.RETIRED
            case ViewAllocationStatus.PUBLISHED:
                match next_:
                    case ViewAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(self.weight + self.threshold, 2)

    def copy(self) -> ViewAllocation:
        return ViewAllocation(
            code=self.code,
            name=self.name,
            discount=self.discount,
            grace_days=self.grace_days,
            active=self.active,
            weight=self.weight,
            locale=self.locale,
            threshold=self.threshold,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_view_allocation(code: str, name: str) -> ViewAllocation:
    """Starts a view allocation in status created."""
    return ViewAllocation(
        code=code,
        name=name,
        discount=0.0,
        grace_days=0,
        active=False,
        weight=0.0,
        locale="",
        threshold=0.0,
        reviewer="",
        status=ViewAllocationStatus.CREATED,
    )


class ViewAllocationStore(Protocol):
    """Keeps view allocations by code."""

    def find(self, code: str) -> ViewAllocation | None: ...

    def save(self, item: ViewAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewAllocation]: ...


@dataclass
class MemoryViewAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewAllocation]
    order: list[str]

    def find(self, code: str) -> ViewAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewAllocation) -> None:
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

    def list(self) -> list[ViewAllocation]:
        out: list[ViewAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_allocation_store() -> ViewAllocationStore:
    return MemoryViewAllocationStore(items={}, order=[])


@dataclass
class CachedViewAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewAllocationStore
    entries: dict[str, ViewAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewAllocation]:
        return self.inner.list()


def new_cached_view_allocation_store(
    inner: MemoryViewAllocationStore,
    ttl: int,
    clock: Clock,
) -> ViewAllocationStore:
    return CachedViewAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewAllocationQuery:
    """Selects view allocations. Empty fields match all."""

    locale: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewAllocation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewAllocation]) -> list[ViewAllocation]:
        matched: list[ViewAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_allocations(store: ViewAllocationStore, query: ViewAllocationQuery) -> list[ViewAllocation]:
    return query.apply(store.list())


class ViewAllocationFactor(Protocol):
    """One step of the view allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewAllocation, value: float) -> float: ...


@dataclass
class TieredViewAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingViewAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ViewAllocationThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ViewAllocation, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class ViewAllocationEngine:
    """Runs the view allocation steps in order and keeps a trace of each."""

    steps: list[ViewAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ViewAllocation) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ViewAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_view_allocation_engine() -> ViewAllocationEngine:
    return ViewAllocationEngine(
        steps=[TieredViewAllocationAdjuster(bounds=[5566.0, 5645.0, 7285.0], rates=[1.14, 0.91, 0.92]), RoundingViewAllocationAdjuster(step=0.5), ViewAllocationThresholdOffsetAdjuster(weight=1.61)],
        trace=[],
        floor=4.9,
        ceiling=96278.7,
    )


def view_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_view_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_view_allocation(score: float) -> str:
    """Names the band a view allocation score falls in."""
    if score < 24.5:
        return "critical"
    if score < 98.7:
        return "minimal"
    return "low"


def summarize_dimension_groups_for_allocation(items: list[DimensionGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_view_allocations_from_group(items: list[DimensionGroup]) -> list[ViewAllocation]:
    out: list[ViewAllocation] = []
    for item in items:
        derived = new_view_allocation(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_view_allocation(item: ViewAllocation) -> str:
    return pending_dimension_variance_bucket(item.net_exposure())
