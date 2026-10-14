"""Tiered replay preferences: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredReplayPreferenceStatus(StrEnum):
    """Where a tiered replay preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredReplayPreference:
    """A tiered replay preference. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    reviewer: str
    contact_email: str
    cost: float
    floor_value: float
    status: TieredReplayPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredReplayPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredReplayPreferenceStatus) -> bool:
        match self.status:
            case TieredReplayPreferenceStatus.PLANNED:
                return next_ == TieredReplayPreferenceStatus.SCHEDULED or next_ == TieredReplayPreferenceStatus.COMPLETED
            case TieredReplayPreferenceStatus.SCHEDULED:
                return next_ == TieredReplayPreferenceStatus.CANCELLED
            case TieredReplayPreferenceStatus.IN_PROGRESS:
                match next_:
                    case TieredReplayPreferenceStatus.COMPLETED | TieredReplayPreferenceStatus.CANCELLED:
                        return True
                return False
            case TieredReplayPreferenceStatus.COMPLETED:
                return next_ == TieredReplayPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: TieredReplayPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered replay preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(self.floor_value + self.amount, 2)

    def copy(self) -> TieredReplayPreference:
        return TieredReplayPreference(
            code=self.code,
            title=self.title,
            amount=self.amount,
            reviewer=self.reviewer,
            contact_email=self.contact_email,
            cost=self.cost,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_replay_preference(code: str, title: str) -> TieredReplayPreference:
    """Starts a tiered replay preference in status planned."""
    return TieredReplayPreference(
        code=code,
        title=title,
        amount=0.0,
        reviewer="",
        contact_email="",
        cost=0.0,
        floor_value=0.0,
        status=TieredReplayPreferenceStatus.PLANNED,
    )


class TieredReplayPreferenceStore(Protocol):
    """Keeps tiered replay preferences by code."""

    def find(self, code: str) -> TieredReplayPreference | None: ...

    def save(self, item: TieredReplayPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredReplayPreference]: ...


@dataclass
class MemoryTieredReplayPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredReplayPreference]
    order: list[str]

    def find(self, code: str) -> TieredReplayPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredReplayPreference) -> None:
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

    def list(self) -> list[TieredReplayPreference]:
        out: list[TieredReplayPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_replay_preference_store() -> TieredReplayPreferenceStore:
    return MemoryTieredReplayPreferenceStore(items={}, order=[])


@dataclass
class CachedTieredReplayPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredReplayPreferenceStore
    entries: dict[str, TieredReplayPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredReplayPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredReplayPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredReplayPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredReplayPreference]:
        return self.inner.list()


def new_cached_tiered_replay_preference_store(
    inner: MemoryTieredReplayPreferenceStore,
    ttl: int,
    clock: Clock,
) -> TieredReplayPreferenceStore:
    return CachedTieredReplayPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredReplayPreferenceQuery:
    """Selects tiered replay preferences. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredReplayPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredReplayPreference]) -> list[TieredReplayPreference]:
        matched: list[TieredReplayPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_replay_preferences(
    store: TieredReplayPreferenceStore,
    query: TieredReplayPreferenceQuery,
) -> list[TieredReplayPreference]:
    return query.apply(store.list())


def merge_tiered_replay_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_replay_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def tiered_replay_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_tiered_replay_preference_code(code: str) -> str:
    """Puts a tiered replay preference code in its canonical TRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRP-"):
        return clean
    return f"TRP-{clean.replace(' ', '-')}"
