"""Fallback steward allocations: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.budget.classification_budget import ClassificationBudget
from acme_data.domains.catalogops.classification.budget.primary_classification_policy import (
    classify_primary_classification_policy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackStewardAllocationStatus(StrEnum):
    """Where a fallback steward allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackStewardAllocation:
    """One fallback steward allocation, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    ends_at: int
    tags: list[str]
    freshness_hours: int
    margin: float
    dataset_id: str
    revision: int
    duration_minutes: int
    version: int
    status: FallbackStewardAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStewardAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackStewardAllocationStatus) -> bool:
        match self.status:
            case FallbackStewardAllocationStatus.NEW:
                match next_:
                    case FallbackStewardAllocationStatus.RUNNING | FallbackStewardAllocationStatus.FAILED:
                        return True
                return False
            case FallbackStewardAllocationStatus.QUEUED:
                return next_ == FallbackStewardAllocationStatus.RUNNING or next_ == FallbackStewardAllocationStatus.DONE
            case FallbackStewardAllocationStatus.RUNNING:
                match next_:
                    case FallbackStewardAllocationStatus.FAILED:
                        return True
                return False
            case FallbackStewardAllocationStatus.DONE:
                match next_:
                    case FallbackStewardAllocationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackStewardAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback steward allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.version) * float(self.freshness_hours), 2)

    def copy(self) -> FallbackStewardAllocation:
        return FallbackStewardAllocation(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            ends_at=self.ends_at,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            margin=self.margin,
            dataset_id=self.dataset_id,
            revision=self.revision,
            duration_minutes=self.duration_minutes,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_steward_allocation(code: str, label: str) -> FallbackStewardAllocation:
    """Starts a fallback steward allocation in status new."""
    return FallbackStewardAllocation(
        code=code,
        label=label,
        ceiling=0.0,
        ends_at=0,
        tags=[],
        freshness_hours=0,
        margin=0.0,
        dataset_id="",
        revision=0,
        duration_minutes=0,
        version=0,
        status=FallbackStewardAllocationStatus.NEW,
    )


class FallbackStewardAllocationStore(Protocol):
    """Keeps fallback steward allocations by code."""

    def find(self, code: str) -> FallbackStewardAllocation | None: ...

    def save(self, item: FallbackStewardAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStewardAllocation]: ...


@dataclass
class MemoryFallbackStewardAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStewardAllocation]
    order: list[str]

    def find(self, code: str) -> FallbackStewardAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStewardAllocation) -> None:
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

    def list(self) -> list[FallbackStewardAllocation]:
        out: list[FallbackStewardAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_steward_allocation_store() -> FallbackStewardAllocationStore:
    return MemoryFallbackStewardAllocationStore(items={}, order=[])


@dataclass
class CachedFallbackStewardAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStewardAllocationStore
    entries: dict[str, FallbackStewardAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStewardAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStewardAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStewardAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStewardAllocation]:
        return self.inner.list()


def new_cached_fallback_steward_allocation_store(
    inner: MemoryFallbackStewardAllocationStore,
    ttl: int,
    clock: Clock,
) -> FallbackStewardAllocationStore:
    return CachedFallbackStewardAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStewardAllocationQuery:
    """Selects fallback steward allocations. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStewardAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStewardAllocation]) -> list[FallbackStewardAllocation]:
        matched: list[FallbackStewardAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_steward_allocations(
    store: FallbackStewardAllocationStore,
    query: FallbackStewardAllocationQuery,
) -> list[FallbackStewardAllocation]:
    return query.apply(store.list())


def fallback_steward_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47573.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47573.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_steward_allocation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_fallback_steward_allocation_code(code: str) -> str:
    """Puts a fallback steward allocation code in its canonical FSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSA-"):
        return clean
    return f"FSA-{clean.replace(' ', '-')}"


def summarize_classification_budgets_for_allocation(items: list[ClassificationBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_fallback_steward_allocations_from_budget(
    items: list[ClassificationBudget],
) -> list[FallbackStewardAllocation]:
    out: list[FallbackStewardAllocation] = []
    for item in items:
        derived = new_fallback_steward_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_fallback_steward_allocation(item: FallbackStewardAllocation) -> str:
    return classify_primary_classification_policy(item.projected_exposure())
