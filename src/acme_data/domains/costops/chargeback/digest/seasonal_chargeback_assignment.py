"""Seasonal chargeback assignments: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalChargebackAssignmentStatus(StrEnum):
    """Where a seasonal chargeback assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalChargebackAssignment:
    """A seasonal chargeback assignment. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    freshness_hours: int
    ratio: float
    capacity: int
    reviewer: str
    retries: int
    cost: float
    updated_at: int
    threshold: float
    status: SeasonalChargebackAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalChargebackAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalChargebackAssignmentStatus) -> bool:
        match self.status:
            case SeasonalChargebackAssignmentStatus.PROPOSED:
                return next_ == SeasonalChargebackAssignmentStatus.WITHDRAWN
            case SeasonalChargebackAssignmentStatus.APPROVED:
                match next_:
                    case SeasonalChargebackAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalChargebackAssignmentStatus.REJECTED:
                match next_:
                    case SeasonalChargebackAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalChargebackAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal chargeback assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'seasonal chargeback assignment'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.retries) * self.ratio, 2)

    def copy(self) -> SeasonalChargebackAssignment:
        return SeasonalChargebackAssignment(
            code=self.code,
            name=self.name,
            active=self.active,
            freshness_hours=self.freshness_hours,
            ratio=self.ratio,
            capacity=self.capacity,
            reviewer=self.reviewer,
            retries=self.retries,
            cost=self.cost,
            updated_at=self.updated_at,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_chargeback_assignment(code: str, name: str) -> SeasonalChargebackAssignment:
    """Starts a seasonal chargeback assignment in status proposed."""
    return SeasonalChargebackAssignment(
        code=code,
        name=name,
        active=False,
        freshness_hours=0,
        ratio=0.0,
        capacity=0,
        reviewer="",
        retries=0,
        cost=0.0,
        updated_at=0,
        threshold=0.0,
        status=SeasonalChargebackAssignmentStatus.PROPOSED,
    )


class SeasonalChargebackAssignmentStore(Protocol):
    """Keeps seasonal chargeback assignments by code."""

    def find(self, code: str) -> SeasonalChargebackAssignment | None: ...

    def save(self, item: SeasonalChargebackAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalChargebackAssignment]: ...


@dataclass
class MemorySeasonalChargebackAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalChargebackAssignment]
    order: list[str]

    def find(self, code: str) -> SeasonalChargebackAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalChargebackAssignment) -> None:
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

    def list(self) -> list[SeasonalChargebackAssignment]:
        out: list[SeasonalChargebackAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_chargeback_assignment_store() -> SeasonalChargebackAssignmentStore:
    return MemorySeasonalChargebackAssignmentStore(items={}, order=[])


@dataclass
class CachedSeasonalChargebackAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalChargebackAssignmentStore
    entries: dict[str, SeasonalChargebackAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalChargebackAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalChargebackAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalChargebackAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalChargebackAssignment]:
        return self.inner.list()


def new_cached_seasonal_chargeback_assignment_store(
    inner: MemorySeasonalChargebackAssignmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalChargebackAssignmentStore:
    return CachedSeasonalChargebackAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalChargebackAssignmentQuery:
    """Selects seasonal chargeback assignments. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalChargebackAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalChargebackAssignment]) -> list[SeasonalChargebackAssignment]:
        matched: list[SeasonalChargebackAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_chargeback_assignments(
    store: SeasonalChargebackAssignmentStore,
    query: SeasonalChargebackAssignmentQuery,
) -> list[SeasonalChargebackAssignment]:
    return query.apply(store.list())


def seasonal_chargeback_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_seasonal_chargeback_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_chargeback_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-chargeback-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
