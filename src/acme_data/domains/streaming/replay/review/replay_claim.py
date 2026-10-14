"""Replay claims: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.slot.consumer_lag_slot import normalize_consumer_lag_slot_code
from acme_data.domains.streaming.consumer_lag.slot.seasonal_consumer_lag_claim import SeasonalConsumerLagClaim
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ReplayClaimStatus(StrEnum):
    """Where a replay claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ReplayClaim:
    """A replay claim as the replay team keeps it."""

    code: str
    title: str
    partition: str
    duration_minutes: int
    drift: float
    sequence: int
    owner_team: str
    priority: int
    cost: float
    column: str
    status: ReplayClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ReplayClaimStatus) -> bool:
        match self.status:
            case ReplayClaimStatus.PLANNED:
                match next_:
                    case ReplayClaimStatus.COMPLETED:
                        return True
                return False
            case ReplayClaimStatus.SCHEDULED:
                match next_:
                    case ReplayClaimStatus.IN_PROGRESS:
                        return True
                return False
            case ReplayClaimStatus.IN_PROGRESS:
                return next_ == ReplayClaimStatus.COMPLETED or next_ == ReplayClaimStatus.CANCELLED
            case ReplayClaimStatus.COMPLETED:
                return next_ == ReplayClaimStatus.CANCELLED
        return False

    def move_to(self, next_: ReplayClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.duration_minutes) + float(self.sequence), 2)

    def copy(self) -> ReplayClaim:
        return ReplayClaim(
            code=self.code,
            title=self.title,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            drift=self.drift,
            sequence=self.sequence,
            owner_team=self.owner_team,
            priority=self.priority,
            cost=self.cost,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_replay_claim(code: str, title: str) -> ReplayClaim:
    """Starts a replay claim in status planned."""
    return ReplayClaim(
        code=code,
        title=title,
        partition="",
        duration_minutes=0,
        drift=0.0,
        sequence=0,
        owner_team="",
        priority=0,
        cost=0.0,
        column="",
        status=ReplayClaimStatus.PLANNED,
    )


class ReplayClaimStore(Protocol):
    """Keeps replay claims by code."""

    def find(self, code: str) -> ReplayClaim | None: ...

    def save(self, item: ReplayClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayClaim]: ...


@dataclass
class MemoryReplayClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayClaim]
    order: list[str]

    def find(self, code: str) -> ReplayClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayClaim) -> None:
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

    def list(self) -> list[ReplayClaim]:
        out: list[ReplayClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_claim_store() -> ReplayClaimStore:
    return MemoryReplayClaimStore(items={}, order=[])


@dataclass
class CachedReplayClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayClaimStore
    entries: dict[str, ReplayClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayClaim]:
        return self.inner.list()


def new_cached_replay_claim_store(inner: MemoryReplayClaimStore, ttl: int, clock: Clock) -> ReplayClaimStore:
    return CachedReplayClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayClaimQuery:
    """Selects replay claims. Empty fields match all."""

    owner_team: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayClaim) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayClaim]) -> list[ReplayClaim]:
        matched: list[ReplayClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_claims(store: ReplayClaimStore, query: ReplayClaimQuery) -> list[ReplayClaim]:
    return query.apply(store.list())


def classify_replay_claim(score: float) -> str:
    """Names the band a replay claim score falls in."""
    if score < 5.2:
        return "medium"
    if score < 51.4:
        return "critical"
    return "low"


def replay_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_seasonal_consumer_lag_claims_for_claim(items: list[SeasonalConsumerLagClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_replay_claims_from_claim(items: list[SeasonalConsumerLagClaim]) -> list[ReplayClaim]:
    out: list[ReplayClaim] = []
    for item in items:
        derived = new_replay_claim(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_replay_claim_extra(item: ReplayClaim) -> str:
    return normalize_consumer_lag_slot_code(item.code)
