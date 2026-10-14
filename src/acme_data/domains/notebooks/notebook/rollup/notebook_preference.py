"""Notebook preferences: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class NotebookPreferenceStatus(StrEnum):
    """Where a notebook preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class NotebookPreference:
    """One notebook preference, with what the planners need to act on it."""

    code: str
    label: str
    rate: float
    description: str
    grace_days: int
    name: str
    freshness_hours: int
    floor_value: float
    row_count: int
    phone: str
    notes: str
    status: NotebookPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: NotebookPreferenceStatus) -> bool:
        match self.status:
            case NotebookPreferenceStatus.OPEN:
                return next_ == NotebookPreferenceStatus.IN_REVIEW
            case NotebookPreferenceStatus.IN_REVIEW:
                match next_:
                    case NotebookPreferenceStatus.ARCHIVED:
                        return True
                return False
            case NotebookPreferenceStatus.RESOLVED:
                return next_ == NotebookPreferenceStatus.ARCHIVED
            case NotebookPreferenceStatus.REOPENED:
                return next_ == NotebookPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: NotebookPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'notebook preference'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.row_count) + self.rate, 2)

    def copy(self) -> NotebookPreference:
        return NotebookPreference(
            code=self.code,
            label=self.label,
            rate=self.rate,
            description=self.description,
            grace_days=self.grace_days,
            name=self.name,
            freshness_hours=self.freshness_hours,
            floor_value=self.floor_value,
            row_count=self.row_count,
            phone=self.phone,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_notebook_preference(code: str, label: str) -> NotebookPreference:
    """Starts a notebook preference in status open."""
    return NotebookPreference(
        code=code,
        label=label,
        rate=0.0,
        description="",
        grace_days=0,
        name="",
        freshness_hours=0,
        floor_value=0.0,
        row_count=0,
        phone="",
        notes="",
        status=NotebookPreferenceStatus.OPEN,
    )


class NotebookPreferenceStore(Protocol):
    """Keeps notebook preferences by code."""

    def find(self, code: str) -> NotebookPreference | None: ...

    def save(self, item: NotebookPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookPreference]: ...


@dataclass
class MemoryNotebookPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookPreference]
    order: list[str]

    def find(self, code: str) -> NotebookPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookPreference) -> None:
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

    def list(self) -> list[NotebookPreference]:
        out: list[NotebookPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_preference_store() -> NotebookPreferenceStore:
    return MemoryNotebookPreferenceStore(items={}, order=[])


@dataclass
class CachedNotebookPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookPreferenceStore
    entries: dict[str, NotebookPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookPreference]:
        return self.inner.list()


def new_cached_notebook_preference_store(
    inner: MemoryNotebookPreferenceStore,
    ttl: int,
    clock: Clock,
) -> NotebookPreferenceStore:
    return CachedNotebookPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class NotebookPreferenceQuery:
    """Selects notebook preferences. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookPreference]) -> list[NotebookPreference]:
        matched: list[NotebookPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_preferences(
    store: NotebookPreferenceStore,
    query: NotebookPreferenceQuery,
) -> list[NotebookPreference]:
    return query.apply(store.list())


def notebook_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_notebook_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96372.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96372.0:
            break
        spent += amount
        accepted += 1
    return accepted
