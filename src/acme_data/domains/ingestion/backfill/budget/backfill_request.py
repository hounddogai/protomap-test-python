"""Backfill requests: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BackfillRequestStatus(StrEnum):
    """Where a backfill request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BackfillRequest:
    """One backfill request, with what the planners need to act on it."""

    code: str
    label: str
    null_ratio: float
    sequence: int
    owner_team: str
    approved: bool
    external_ref: str
    status: BackfillRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BackfillRequestStatus) -> bool:
        match self.status:
            case BackfillRequestStatus.PLANNED:
                return next_ == BackfillRequestStatus.COMPLETED or next_ == BackfillRequestStatus.CANCELLED
            case BackfillRequestStatus.SCHEDULED:
                return next_ == BackfillRequestStatus.IN_PROGRESS or next_ == BackfillRequestStatus.CANCELLED
            case BackfillRequestStatus.IN_PROGRESS:
                match next_:
                    case BackfillRequestStatus.COMPLETED | BackfillRequestStatus.CANCELLED:
                        return True
                return False
            case BackfillRequestStatus.COMPLETED:
                return next_ == BackfillRequestStatus.CANCELLED
        return False

    def move_to(self, next_: BackfillRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(self.null_ratio * float(self.sequence), 2)

    def copy(self) -> BackfillRequest:
        return BackfillRequest(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            owner_team=self.owner_team,
            approved=self.approved,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_backfill_request(code: str, label: str) -> BackfillRequest:
    """Starts a backfill request in status planned."""
    return BackfillRequest(
        code=code,
        label=label,
        null_ratio=0.0,
        sequence=0,
        owner_team="",
        approved=False,
        external_ref="",
        status=BackfillRequestStatus.PLANNED,
    )


class BackfillRequestStore(Protocol):
    """Keeps backfill requests by code."""

    def find(self, code: str) -> BackfillRequest | None: ...

    def save(self, item: BackfillRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillRequest]: ...


@dataclass
class MemoryBackfillRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillRequest]
    order: list[str]

    def find(self, code: str) -> BackfillRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillRequest) -> None:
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

    def list(self) -> list[BackfillRequest]:
        out: list[BackfillRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_request_store() -> BackfillRequestStore:
    return MemoryBackfillRequestStore(items={}, order=[])


@dataclass
class CachedBackfillRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillRequestStore
    entries: dict[str, BackfillRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillRequest]:
        return self.inner.list()


def new_cached_backfill_request_store(
    inner: MemoryBackfillRequestStore,
    ttl: int,
    clock: Clock,
) -> BackfillRequestStore:
    return CachedBackfillRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillRequestQuery:
    """Selects backfill requests. Empty fields match all."""

    owner_team: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillRequest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillRequest]) -> list[BackfillRequest]:
        matched: list[BackfillRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_requests(store: BackfillRequestStore, query: BackfillRequestQuery) -> list[BackfillRequest]:
    return query.apply(store.list())


def probe_backfill_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def backfill_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_backfill_request(score: float) -> str:
    """Names the band a backfill request score falls in."""
    if score < 18.1:
        return "ok"
    if score < 92.1:
        return "critical"
    return "high"


def merge_backfill_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
