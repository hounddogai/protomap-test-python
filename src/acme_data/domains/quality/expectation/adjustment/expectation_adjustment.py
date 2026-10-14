"""Expectation adjustments: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ExpectationAdjustmentStatus(StrEnum):
    """Where a expectation adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExpectationAdjustment:
    """A expectation adjustment as the expectation team keeps it."""

    code: str
    label: str
    owner_team: str
    currency: str
    active: bool
    dataset_id: str
    budget: float
    status: ExpectationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExpectationAdjustmentStatus) -> bool:
        match self.status:
            case ExpectationAdjustmentStatus.NEW:
                return next_ == ExpectationAdjustmentStatus.DONE
            case ExpectationAdjustmentStatus.QUEUED:
                return next_ == ExpectationAdjustmentStatus.RUNNING
            case ExpectationAdjustmentStatus.RUNNING:
                return next_ == ExpectationAdjustmentStatus.FAILED
            case ExpectationAdjustmentStatus.DONE:
                return next_ == ExpectationAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: ExpectationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> ExpectationAdjustment:
        return ExpectationAdjustment(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            currency=self.currency,
            active=self.active,
            dataset_id=self.dataset_id,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_expectation_adjustment(code: str, label: str) -> ExpectationAdjustment:
    """Starts a expectation adjustment in status new."""
    return ExpectationAdjustment(
        code=code,
        label=label,
        owner_team="",
        currency="",
        active=False,
        dataset_id="",
        budget=0.0,
        status=ExpectationAdjustmentStatus.NEW,
    )


class ExpectationAdjustmentStore(Protocol):
    """Keeps expectation adjustments by code."""

    def find(self, code: str) -> ExpectationAdjustment | None: ...

    def save(self, item: ExpectationAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationAdjustment]: ...


@dataclass
class MemoryExpectationAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationAdjustment]
    order: list[str]

    def find(self, code: str) -> ExpectationAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationAdjustment) -> None:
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

    def list(self) -> list[ExpectationAdjustment]:
        out: list[ExpectationAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_adjustment_store() -> ExpectationAdjustmentStore:
    return MemoryExpectationAdjustmentStore(items={}, order=[])


@dataclass
class CachedExpectationAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationAdjustmentStore
    entries: dict[str, ExpectationAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationAdjustment]:
        return self.inner.list()


def new_cached_expectation_adjustment_store(
    inner: MemoryExpectationAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ExpectationAdjustmentStore:
    return CachedExpectationAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationAdjustmentQuery:
    """Selects expectation adjustments. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationAdjustment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationAdjustment]) -> list[ExpectationAdjustment]:
        matched: list[ExpectationAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_adjustments(
    store: ExpectationAdjustmentStore,
    query: ExpectationAdjustmentQuery,
) -> list[ExpectationAdjustment]:
    return query.apply(store.list())


def expectation_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def expectation_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
