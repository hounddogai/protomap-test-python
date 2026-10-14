"""Primary storage tier allocations: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.pending_cost_allocation.regional_query_cost_allocation import (
    RegionalQueryCostAllocation,
)
from acme_data.domains.costops.query_cost.pending_cost_allocation.rolling_query_cost_agreement import (
    rolling_query_cost_agreement_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryStorageTierAllocationStatus(StrEnum):
    """Where a primary storage tier allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryStorageTierAllocation:
    """The record of a primary storage tier allocation and its current status."""

    code: str
    title: str
    margin: float
    expires_at: int
    description: str
    partition: str
    ends_at: int
    score: float
    cost: float
    null_ratio: float
    summary: str
    status: PrimaryStorageTierAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryStorageTierAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryStorageTierAllocationStatus) -> bool:
        match self.status:
            case PrimaryStorageTierAllocationStatus.OPEN:
                match next_:
                    case PrimaryStorageTierAllocationStatus.REOPENED:
                        return True
                return False
            case PrimaryStorageTierAllocationStatus.IN_REVIEW:
                match next_:
                    case PrimaryStorageTierAllocationStatus.RESOLVED:
                        return True
                return False
            case PrimaryStorageTierAllocationStatus.RESOLVED:
                match next_:
                    case PrimaryStorageTierAllocationStatus.REOPENED | PrimaryStorageTierAllocationStatus.ARCHIVED:
                        return True
                return False
            case PrimaryStorageTierAllocationStatus.REOPENED:
                match next_:
                    case PrimaryStorageTierAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryStorageTierAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary storage tier allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'primary storage tier allocation'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.null_ratio * self.score, 2)

    def copy(self) -> PrimaryStorageTierAllocation:
        return PrimaryStorageTierAllocation(
            code=self.code,
            title=self.title,
            margin=self.margin,
            expires_at=self.expires_at,
            description=self.description,
            partition=self.partition,
            ends_at=self.ends_at,
            score=self.score,
            cost=self.cost,
            null_ratio=self.null_ratio,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_storage_tier_allocation(code: str, title: str) -> PrimaryStorageTierAllocation:
    """Starts a primary storage tier allocation in status open."""
    return PrimaryStorageTierAllocation(
        code=code,
        title=title,
        margin=0.0,
        expires_at=0,
        description="",
        partition="",
        ends_at=0,
        score=0.0,
        cost=0.0,
        null_ratio=0.0,
        summary="",
        status=PrimaryStorageTierAllocationStatus.OPEN,
    )


class PrimaryStorageTierAllocationRule(Protocol):
    """A rule a primary storage tier allocation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryStorageTierAllocation) -> list[str]: ...


@dataclass
class PrimaryStorageTierAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryStorageTierAllocation) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryStorageTierAllocationRequiredCodeRule:
    message: str

    def check(self, item: PrimaryStorageTierAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStorageTierAllocationTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryStorageTierAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStorageTierAllocationValidator:
    """Runs every rule of a primary storage tier allocation."""

    rules: list[PrimaryStorageTierAllocationRule]

    def validate(self, item: PrimaryStorageTierAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryStorageTierAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryStorageTierAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_storage_tier_allocation_validator() -> PrimaryStorageTierAllocationValidator:
    return PrimaryStorageTierAllocationValidator(
        rules=[PrimaryStorageTierAllocationEndsAtRangeRule(min=64, max=86400), PrimaryStorageTierAllocationRequiredCodeRule(message="primary storage tier allocation needs an entry"), PrimaryStorageTierAllocationTitleLengthRule(max_length=16)],
    )


class PrimaryStorageTierAllocationStore(Protocol):
    """Keeps primary storage tier allocations by code."""

    def find(self, code: str) -> PrimaryStorageTierAllocation | None: ...

    def save(self, item: PrimaryStorageTierAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryStorageTierAllocation]: ...


@dataclass
class MemoryPrimaryStorageTierAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryStorageTierAllocation]
    order: list[str]

    def find(self, code: str) -> PrimaryStorageTierAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryStorageTierAllocation) -> None:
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

    def list(self) -> list[PrimaryStorageTierAllocation]:
        out: list[PrimaryStorageTierAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_storage_tier_allocation_store() -> PrimaryStorageTierAllocationStore:
    return MemoryPrimaryStorageTierAllocationStore(items={}, order=[])


@dataclass
class CachedPrimaryStorageTierAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryStorageTierAllocationStore
    entries: dict[str, PrimaryStorageTierAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryStorageTierAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryStorageTierAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryStorageTierAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryStorageTierAllocation]:
        return self.inner.list()


def new_cached_primary_storage_tier_allocation_store(
    inner: MemoryPrimaryStorageTierAllocationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryStorageTierAllocationStore:
    return CachedPrimaryStorageTierAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryStorageTierAllocationQuery:
    """Selects primary storage tier allocations. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryStorageTierAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryStorageTierAllocation]) -> list[PrimaryStorageTierAllocation]:
        matched: list[PrimaryStorageTierAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_storage_tier_allocations(
    store: PrimaryStorageTierAllocationStore,
    query: PrimaryStorageTierAllocationQuery,
) -> list[PrimaryStorageTierAllocation]:
    return query.apply(store.list())


class PrimaryStorageTierAllocationFactor(Protocol):
    """One step of the primary storage tier allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryStorageTierAllocation, value: float) -> float: ...


@dataclass
class TieredPrimaryStorageTierAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryStorageTierAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryStorageTierAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryStorageTierAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryStorageTierAllocationMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: PrimaryStorageTierAllocation, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class RoundingPrimaryStorageTierAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryStorageTierAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryStorageTierAllocationEngine:
    """Runs the primary storage tier allocation steps in order and keeps a trace of each."""

    steps: list[PrimaryStorageTierAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryStorageTierAllocation) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryStorageTierAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_storage_tier_allocation_engine() -> PrimaryStorageTierAllocationEngine:
    return PrimaryStorageTierAllocationEngine(
        steps=[TieredPrimaryStorageTierAllocationAdjuster(bounds=[2009.0, 2556.0, 7142.0], rates=[0.98, 0.83, 1.17]), PercentPrimaryStorageTierAllocationAdjuster(percent=-21.9), PrimaryStorageTierAllocationMarginOffsetAdjuster(weight=0.91), RoundingPrimaryStorageTierAllocationAdjuster(step=0.5)],
        trace=[],
        floor=5.0,
        ceiling=97107.1,
    )


@dataclass
class PrimaryStorageTierAllocationView:
    """How screens and exports show a primary storage tier allocation."""

    code: str
    title: str
    margin: str
    expires_at: str
    description: str
    partition: str
    ends_at: str
    score: str
    cost: str
    null_ratio: str
    summary: str
    status_label: str


def to_primary_storage_tier_allocation_view(item: PrimaryStorageTierAllocation) -> PrimaryStorageTierAllocationView:
    return PrimaryStorageTierAllocationView(
        code=truncate(item.code, 64),
        title=item.title,
        margin=format(item.margin, ".2f"),
        expires_at=str(item.expires_at),
        description=item.description,
        partition=item.partition,
        ends_at=str(item.ends_at),
        score=format(item.score, ".2f"),
        cost=format(item.cost, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_primary_storage_tier_allocation_views(
    items: list[PrimaryStorageTierAllocation],
) -> list[PrimaryStorageTierAllocationView]:
    views: list[PrimaryStorageTierAllocationView] = []
    for item in items:
        views.append(to_primary_storage_tier_allocation_view(item))
    return views


def sum_primary_storage_tier_allocation_view(view: PrimaryStorageTierAllocationView) -> float:
    parsed_margin = float(view.margin)
    parsed_expires_at = int(view.expires_at)
    parsed_ends_at = int(view.ends_at)
    return parsed_margin + float(parsed_expires_at) + float(parsed_ends_at)


@dataclass
class PrimaryStorageTierAllocationService:
    """Moves primary storage tier allocations through their life cycle and keeps a journal of what it did."""

    store: PrimaryStorageTierAllocationStore
    validator: PrimaryStorageTierAllocationValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryStorageTierAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryStorageTierAllocationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryStorageTierAllocationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier allocation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_storage_tier_allocation_service(
    store: PrimaryStorageTierAllocationStore,
    clock: Clock,
) -> PrimaryStorageTierAllocationService:
    return PrimaryStorageTierAllocationService(
        store=store,
        validator=default_primary_storage_tier_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_storage_tier_allocation_engine(),
    )


def probe_primary_storage_tier_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-storage-tier-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_storage_tier_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_primary_storage_tier_allocation(score: float) -> str:
    """Names the band a primary storage tier allocation score falls in."""
    if score < 38.1:
        return "ok"
    if score < 38.8:
        return "watch"
    if score < 81.3:
        return "high"
    return "minimal"


def summarize_regional_query_cost_allocations_for_allocation(
    items: list[RegionalQueryCostAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_storage_tier_allocations_from_allocation(
    items: list[RegionalQueryCostAllocation],
) -> list[PrimaryStorageTierAllocation]:
    out: list[PrimaryStorageTierAllocation] = []
    for item in items:
        derived = new_primary_storage_tier_allocation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_primary_storage_tier_allocation(item: PrimaryStorageTierAllocation) -> str:
    return rolling_query_cost_agreement_bucket(item.adjusted_exposure())
