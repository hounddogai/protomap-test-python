"""Sync run summaries: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SyncRunSummaryStatus(StrEnum):
    """Where a sync run summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SyncRunSummary:
    """A sync run summary as the sync run team keeps it."""

    code: str
    name: str
    timezone: str
    quantity: int
    column: str
    drift: float
    status: SyncRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SyncRunSummaryStatus) -> bool:
        match self.status:
            case SyncRunSummaryStatus.PLANNED:
                return next_ == SyncRunSummaryStatus.IN_PROGRESS
            case SyncRunSummaryStatus.SCHEDULED:
                return next_ == SyncRunSummaryStatus.IN_PROGRESS or next_ == SyncRunSummaryStatus.COMPLETED
            case SyncRunSummaryStatus.IN_PROGRESS:
                return next_ == SyncRunSummaryStatus.COMPLETED or next_ == SyncRunSummaryStatus.CANCELLED
            case SyncRunSummaryStatus.COMPLETED:
                match next_:
                    case SyncRunSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_volume(self) -> float:
        return round(self.drift * float(self.quantity), 2)

    def copy(self) -> SyncRunSummary:
        return SyncRunSummary(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            quantity=self.quantity,
            column=self.column,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_sync_run_summary(code: str, name: str) -> SyncRunSummary:
    """Starts a sync run summary in status planned."""
    return SyncRunSummary(
        code=code,
        name=name,
        timezone="",
        quantity=0,
        column="",
        drift=0.0,
        status=SyncRunSummaryStatus.PLANNED,
    )


class SyncRunSummaryStore(Protocol):
    """Keeps sync run summaries by code."""

    def find(self, code: str) -> SyncRunSummary | None: ...

    def save(self, item: SyncRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunSummary]: ...


@dataclass
class MemorySyncRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunSummary]
    order: list[str]

    def find(self, code: str) -> SyncRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunSummary) -> None:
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

    def list(self) -> list[SyncRunSummary]:
        out: list[SyncRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_summary_store() -> SyncRunSummaryStore:
    return MemorySyncRunSummaryStore(items={}, order=[])


@dataclass
class CachedSyncRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunSummaryStore
    entries: dict[str, SyncRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunSummary]:
        return self.inner.list()


def new_cached_sync_run_summary_store(
    inner: MemorySyncRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> SyncRunSummaryStore:
    return CachedSyncRunSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunSummaryQuery:
    """Selects sync run summaries. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunSummary]) -> list[SyncRunSummary]:
        matched: list[SyncRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_summaries(store: SyncRunSummaryStore, query: SyncRunSummaryQuery) -> list[SyncRunSummary]:
    return query.apply(store.list())


@dataclass
class SyncRunSummaryView:
    """How screens and exports show a sync run summary."""

    code: str
    name_text: str
    timezone: str
    quantity_text: str
    column: str
    drift: str
    status_label: str


def to_sync_run_summary_view(item: SyncRunSummary) -> SyncRunSummaryView:
    return SyncRunSummaryView(
        code=item.code,
        name_text=item.name,
        timezone=item.timezone,
        quantity_text=str(item.quantity),
        column=item.column,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_summary_views(items: list[SyncRunSummary]) -> list[SyncRunSummaryView]:
    views: list[SyncRunSummaryView] = []
    for item in items:
        views.append(to_sync_run_summary_view(item))
    return views


def sum_sync_run_summary_view(view: SyncRunSummaryView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_drift = float(view.drift)
    return float(parsed_quantity) + parsed_drift


def probe_sync_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_sync_run_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
