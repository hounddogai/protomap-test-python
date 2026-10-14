"""Retention reservations: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RetentionReservationStatus(StrEnum):
    """Where a retention reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RetentionReservation:
    """A retention reservation as the retention team keeps it."""

    code: str
    name: str
    created_at: int
    expires_at: int
    capacity: int
    job_id: str
    status: RetentionReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RetentionReservationStatus) -> bool:
        match self.status:
            case RetentionReservationStatus.OPEN:
                match next_:
                    case RetentionReservationStatus.RESOLVED | RetentionReservationStatus.REOPENED:
                        return True
                return False
            case RetentionReservationStatus.IN_REVIEW:
                match next_:
                    case RetentionReservationStatus.RESOLVED:
                        return True
                return False
            case RetentionReservationStatus.RESOLVED:
                return next_ == RetentionReservationStatus.REOPENED or next_ == RetentionReservationStatus.ARCHIVED
            case RetentionReservationStatus.REOPENED:
                return next_ == RetentionReservationStatus.ARCHIVED
        return False

    def move_to(self, next_: RetentionReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(float(self.capacity) * float(self.expires_at), 2)

    def copy(self) -> RetentionReservation:
        return RetentionReservation(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            expires_at=self.expires_at,
            capacity=self.capacity,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_reservation(code: str, name: str) -> RetentionReservation:
    """Starts a retention reservation in status open."""
    return RetentionReservation(
        code=code,
        name=name,
        created_at=0,
        expires_at=0,
        capacity=0,
        job_id="",
        status=RetentionReservationStatus.OPEN,
    )


class RetentionReservationStore(Protocol):
    """Keeps retention reservations by code."""

    def find(self, code: str) -> RetentionReservation | None: ...

    def save(self, item: RetentionReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionReservation]: ...


@dataclass
class MemoryRetentionReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionReservation]
    order: list[str]

    def find(self, code: str) -> RetentionReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionReservation) -> None:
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

    def list(self) -> list[RetentionReservation]:
        out: list[RetentionReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_reservation_store() -> RetentionReservationStore:
    return MemoryRetentionReservationStore(items={}, order=[])


@dataclass
class CachedRetentionReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionReservationStore
    entries: dict[str, RetentionReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionReservation]:
        return self.inner.list()


def new_cached_retention_reservation_store(
    inner: MemoryRetentionReservationStore,
    ttl: int,
    clock: Clock,
) -> RetentionReservationStore:
    return CachedRetentionReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RetentionReservationQuery:
    """Selects retention reservations. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionReservation]) -> list[RetentionReservation]:
        matched: list[RetentionReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_reservations(
    store: RetentionReservationStore,
    query: RetentionReservationQuery,
) -> list[RetentionReservation]:
    return query.apply(store.list())


def retention_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_retention_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_retention_reservation(score: float) -> str:
    """Names the band a retention reservation score falls in."""
    if score < 7.8:
        return "high"
    if score < 34.4:
        return "medium"
    return "elevated"


def retention_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
