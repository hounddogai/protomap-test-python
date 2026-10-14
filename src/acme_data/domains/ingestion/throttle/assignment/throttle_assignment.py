"""Throttle assignments: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ThrottleAssignmentStatus(StrEnum):
    """Where a throttle assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ThrottleAssignment:
    """One throttle assignment, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    rate: float
    priority: int
    budget: float
    status: ThrottleAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ThrottleAssignmentStatus) -> bool:
        match self.status:
            case ThrottleAssignmentStatus.NEW:
                return next_ == ThrottleAssignmentStatus.QUEUED
            case ThrottleAssignmentStatus.QUEUED:
                match next_:
                    case ThrottleAssignmentStatus.DONE:
                        return True
                return False
            case ThrottleAssignmentStatus.RUNNING:
                match next_:
                    case ThrottleAssignmentStatus.DONE:
                        return True
                return False
            case ThrottleAssignmentStatus.DONE:
                return next_ == ThrottleAssignmentStatus.FAILED
        return False

    def move_to(self, next_: ThrottleAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'throttle assignment'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.priority) * self.rate, 2)

    def copy(self) -> ThrottleAssignment:
        return ThrottleAssignment(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            rate=self.rate,
            priority=self.priority,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_throttle_assignment(code: str, name: str) -> ThrottleAssignment:
    """Starts a throttle assignment in status new."""
    return ThrottleAssignment(
        code=code,
        name=name,
        model_id="",
        rate=0.0,
        priority=0,
        budget=0.0,
        status=ThrottleAssignmentStatus.NEW,
    )


class ThrottleAssignmentStore(Protocol):
    """Keeps throttle assignments by code."""

    def find(self, code: str) -> ThrottleAssignment | None: ...

    def save(self, item: ThrottleAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleAssignment]: ...


@dataclass
class MemoryThrottleAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleAssignment]
    order: list[str]

    def find(self, code: str) -> ThrottleAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleAssignment) -> None:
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

    def list(self) -> list[ThrottleAssignment]:
        out: list[ThrottleAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_assignment_store() -> ThrottleAssignmentStore:
    return MemoryThrottleAssignmentStore(items={}, order=[])


@dataclass
class CachedThrottleAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleAssignmentStore
    entries: dict[str, ThrottleAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleAssignment]:
        return self.inner.list()


def new_cached_throttle_assignment_store(
    inner: MemoryThrottleAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ThrottleAssignmentStore:
    return CachedThrottleAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ThrottleAssignmentQuery:
    """Selects throttle assignments. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleAssignment]) -> list[ThrottleAssignment]:
        matched: list[ThrottleAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_assignments(
    store: ThrottleAssignmentStore,
    query: ThrottleAssignmentQuery,
) -> list[ThrottleAssignment]:
    return query.apply(store.list())


def throttle_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49736.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49736.0:
            break
        spent += amount
        accepted += 1
    return accepted


def throttle_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
