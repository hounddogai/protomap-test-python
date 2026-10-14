"""Seasonal sync run budgets: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.draft.default_throttle_draft import classify_default_throttle_draft
from acme_data.domains.ingestion.throttle.draft.weighted_throttle_slot import WeightedThrottleSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class SeasonalSyncRunBudgetStatus(StrEnum):
    """Where a seasonal sync run budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalSyncRunBudget:
    """A seasonal sync run budget. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    ceiling: float
    visible: bool
    archived: bool
    status: SeasonalSyncRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSyncRunBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSyncRunBudgetStatus) -> bool:
        match self.status:
            case SeasonalSyncRunBudgetStatus.IDLE:
                return next_ == SeasonalSyncRunBudgetStatus.READY or next_ == SeasonalSyncRunBudgetStatus.STOPPED
            case SeasonalSyncRunBudgetStatus.WARMING:
                match next_:
                    case SeasonalSyncRunBudgetStatus.DRAINING | SeasonalSyncRunBudgetStatus.STOPPED:
                        return True
                return False
            case SeasonalSyncRunBudgetStatus.READY:
                return next_ == SeasonalSyncRunBudgetStatus.STOPPED
            case SeasonalSyncRunBudgetStatus.DRAINING:
                match next_:
                    case SeasonalSyncRunBudgetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalSyncRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal sync run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> SeasonalSyncRunBudget:
        return SeasonalSyncRunBudget(
            code=self.code,
            title=self.title,
            approved=self.approved,
            ceiling=self.ceiling,
            visible=self.visible,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_sync_run_budget(code: str, title: str) -> SeasonalSyncRunBudget:
    """Starts a seasonal sync run budget in status idle."""
    return SeasonalSyncRunBudget(
        code=code,
        title=title,
        approved=False,
        ceiling=0.0,
        visible=False,
        archived=False,
        status=SeasonalSyncRunBudgetStatus.IDLE,
    )


class SeasonalSyncRunBudgetStore(Protocol):
    """Keeps seasonal sync run budgets by code."""

    def find(self, code: str) -> SeasonalSyncRunBudget | None: ...

    def save(self, item: SeasonalSyncRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSyncRunBudget]: ...


@dataclass
class MemorySeasonalSyncRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSyncRunBudget]
    order: list[str]

    def find(self, code: str) -> SeasonalSyncRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSyncRunBudget) -> None:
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

    def list(self) -> list[SeasonalSyncRunBudget]:
        out: list[SeasonalSyncRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_sync_run_budget_store() -> SeasonalSyncRunBudgetStore:
    return MemorySeasonalSyncRunBudgetStore(items={}, order=[])


@dataclass
class CachedSeasonalSyncRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSyncRunBudgetStore
    entries: dict[str, SeasonalSyncRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSyncRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSyncRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSyncRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSyncRunBudget]:
        return self.inner.list()


def new_cached_seasonal_sync_run_budget_store(
    inner: MemorySeasonalSyncRunBudgetStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSyncRunBudgetStore:
    return CachedSeasonalSyncRunBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSyncRunBudgetQuery:
    """Selects seasonal sync run budgets. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSyncRunBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSyncRunBudget]) -> list[SeasonalSyncRunBudget]:
        matched: list[SeasonalSyncRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_sync_run_budgets(
    store: SeasonalSyncRunBudgetStore,
    query: SeasonalSyncRunBudgetQuery,
) -> list[SeasonalSyncRunBudget]:
    return query.apply(store.list())


def seasonal_sync_run_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_sync_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def seasonal_sync_run_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_weighted_throttle_slots_for_budget(items: list[WeightedThrottleSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_seasonal_sync_run_budgets_from_slot(items: list[WeightedThrottleSlot]) -> list[SeasonalSyncRunBudget]:
    out: list[SeasonalSyncRunBudget] = []
    for item in items:
        derived = new_seasonal_sync_run_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_seasonal_sync_run_budget(item: SeasonalSyncRunBudget) -> str:
    return classify_default_throttle_draft(item.measured_value())
