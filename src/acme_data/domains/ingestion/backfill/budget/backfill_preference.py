"""Backfill preferences: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.audit.cursor_batch import CursorBatch, cursor_batch_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BackfillPreferenceStatus(StrEnum):
    """Where a backfill preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillPreference:
    """The record of a backfill preference and its current status."""

    code: str
    title: str
    sequence: int
    reviewer: str
    attempts: int
    threshold: float
    partition: str
    version: int
    freshness_hours: int
    status: BackfillPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillPreferenceStatus) -> bool:
        match self.status:
            case BackfillPreferenceStatus.CREATED:
                return next_ == BackfillPreferenceStatus.PUBLISHED
            case BackfillPreferenceStatus.VALIDATED:
                return next_ == BackfillPreferenceStatus.PUBLISHED
            case BackfillPreferenceStatus.PUBLISHED:
                match next_:
                    case BackfillPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'backfill preference'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.attempts) * float(self.sequence), 2)

    def copy(self) -> BackfillPreference:
        return BackfillPreference(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            reviewer=self.reviewer,
            attempts=self.attempts,
            threshold=self.threshold,
            partition=self.partition,
            version=self.version,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_backfill_preference(code: str, title: str) -> BackfillPreference:
    """Starts a backfill preference in status created."""
    return BackfillPreference(
        code=code,
        title=title,
        sequence=0,
        reviewer="",
        attempts=0,
        threshold=0.0,
        partition="",
        version=0,
        freshness_hours=0,
        status=BackfillPreferenceStatus.CREATED,
    )


class BackfillPreferenceStore(Protocol):
    """Keeps backfill preferences by code."""

    def find(self, code: str) -> BackfillPreference | None: ...

    def save(self, item: BackfillPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillPreference]: ...


@dataclass
class MemoryBackfillPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillPreference]
    order: list[str]

    def find(self, code: str) -> BackfillPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillPreference) -> None:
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

    def list(self) -> list[BackfillPreference]:
        out: list[BackfillPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_preference_store() -> BackfillPreferenceStore:
    return MemoryBackfillPreferenceStore(items={}, order=[])


@dataclass
class CachedBackfillPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillPreferenceStore
    entries: dict[str, BackfillPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillPreference]:
        return self.inner.list()


def new_cached_backfill_preference_store(
    inner: MemoryBackfillPreferenceStore,
    ttl: int,
    clock: Clock,
) -> BackfillPreferenceStore:
    return CachedBackfillPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BackfillPreferenceQuery:
    """Selects backfill preferences. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillPreference]) -> list[BackfillPreference]:
        matched: list[BackfillPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_preferences(
    store: BackfillPreferenceStore,
    query: BackfillPreferenceQuery,
) -> list[BackfillPreference]:
    return query.apply(store.list())


@dataclass
class BackfillPreferenceView:
    """How screens and exports show a backfill preference."""

    code_text: str
    title: str
    sequence: str
    reviewer: str
    attempts_text: str
    threshold: str
    partition: str
    version: str
    freshness_hours_text: str
    status_label: str


def to_backfill_preference_view(item: BackfillPreference) -> BackfillPreferenceView:
    return BackfillPreferenceView(
        code_text=item.code,
        title=item.title,
        sequence=str(item.sequence),
        reviewer=item.reviewer,
        attempts_text=str(item.attempts),
        threshold=format(item.threshold, ".2f"),
        partition=item.partition,
        version=str(item.version),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_preference_views(items: list[BackfillPreference]) -> list[BackfillPreferenceView]:
    views: list[BackfillPreferenceView] = []
    for item in items:
        views.append(to_backfill_preference_view(item))
    return views


def sum_backfill_preference_view(view: BackfillPreferenceView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_attempts = int(view.attempts_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_sequence) + float(parsed_attempts) + parsed_threshold


def probe_backfill_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def backfill_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_backfill_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cursor_batches_for_preference(items: list[CursorBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_backfill_preferences_from_batch(items: list[CursorBatch]) -> list[BackfillPreference]:
    out: list[BackfillPreference] = []
    for item in items:
        derived = new_backfill_preference(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_backfill_preference(item: BackfillPreference) -> str:
    return cursor_batch_bucket(item.weighted_volume())
