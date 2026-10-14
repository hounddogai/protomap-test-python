"""Sync run rollups: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.bundle.seasonal_throttle_score import seasonal_throttle_score_weight
from acme_data.domains.ingestion.throttle.bundle.weighted_throttle_ledger import WeightedThrottleLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SyncRunRollupStatus(StrEnum):
    """Where a sync run rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SyncRunRollup:
    """A sync run rollup. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    freshness_hours: int
    budget: float
    status: SyncRunRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SyncRunRollupStatus) -> bool:
        match self.status:
            case SyncRunRollupStatus.NEW:
                match next_:
                    case SyncRunRollupStatus.QUEUED | SyncRunRollupStatus.DONE:
                        return True
                return False
            case SyncRunRollupStatus.QUEUED:
                return next_ == SyncRunRollupStatus.RUNNING or next_ == SyncRunRollupStatus.DONE
            case SyncRunRollupStatus.RUNNING:
                return next_ == SyncRunRollupStatus.DONE
            case SyncRunRollupStatus.DONE:
                return next_ == SyncRunRollupStatus.FAILED
        return False

    def move_to(self, next_: SyncRunRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'sync run rollup'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.budget - float(self.freshness_hours), 2)

    def copy(self) -> SyncRunRollup:
        return SyncRunRollup(
            code=self.code,
            label=self.label,
            segment=self.segment,
            freshness_hours=self.freshness_hours,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_sync_run_rollup(code: str, label: str) -> SyncRunRollup:
    """Starts a sync run rollup in status new."""
    return SyncRunRollup(
        code=code,
        label=label,
        segment="",
        freshness_hours=0,
        budget=0.0,
        status=SyncRunRollupStatus.NEW,
    )


class SyncRunRollupStore(Protocol):
    """Keeps sync run rollups by code."""

    def find(self, code: str) -> SyncRunRollup | None: ...

    def save(self, item: SyncRunRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunRollup]: ...


@dataclass
class MemorySyncRunRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunRollup]
    order: list[str]

    def find(self, code: str) -> SyncRunRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunRollup) -> None:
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

    def list(self) -> list[SyncRunRollup]:
        out: list[SyncRunRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_rollup_store() -> SyncRunRollupStore:
    return MemorySyncRunRollupStore(items={}, order=[])


@dataclass
class CachedSyncRunRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunRollupStore
    entries: dict[str, SyncRunRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunRollup]:
        return self.inner.list()


def new_cached_sync_run_rollup_store(inner: MemorySyncRunRollupStore, ttl: int, clock: Clock) -> SyncRunRollupStore:
    return CachedSyncRunRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunRollupQuery:
    """Selects sync run rollups. Empty fields match all."""

    segment: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunRollup]) -> list[SyncRunRollup]:
        matched: list[SyncRunRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_rollups(store: SyncRunRollupStore, query: SyncRunRollupQuery) -> list[SyncRunRollup]:
    return query.apply(store.list())


@dataclass
class SyncRunRollupView:
    """How screens and exports show a sync run rollup."""

    code: str
    label: str
    segment_text: str
    freshness_hours_text: str
    budget_text: str
    status_label: str


def to_sync_run_rollup_view(item: SyncRunRollup) -> SyncRunRollupView:
    return SyncRunRollupView(
        code=item.code,
        label=truncate(item.label, 40),
        segment_text=truncate(item.segment, 40),
        freshness_hours_text=str(item.freshness_hours),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_rollup_views(items: list[SyncRunRollup]) -> list[SyncRunRollupView]:
    views: list[SyncRunRollupView] = []
    for item in items:
        views.append(to_sync_run_rollup_view(item))
    return views


def sum_sync_run_rollup_view(view: SyncRunRollupView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_budget = float(view.budget_text)
    return float(parsed_freshness_hours) + parsed_budget


def sync_run_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_sync_run_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("sync-run-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_throttle_ledgers_for_rollup(items: list[WeightedThrottleLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_sync_run_rollups_from_ledger(items: list[WeightedThrottleLedger]) -> list[SyncRunRollup]:
    out: list[SyncRunRollup] = []
    for item in items:
        derived = new_sync_run_rollup(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_sync_run_rollup(item: SyncRunRollup) -> float:
    return seasonal_throttle_score_weight(7, True)
