"""Scheduled snapshot budgets: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.entry.seasonal_export_mapping import (
    SeasonalExportMapping,
    classify_seasonal_export_mapping,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledSnapshotBudgetStatus(StrEnum):
    """Where a scheduled snapshot budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledSnapshotBudget:
    """The record of a scheduled snapshot budget and its current status."""

    code: str
    title: str
    ratio: float
    tags: list[str]
    watermark: int
    owner_id: str
    null_ratio: float
    schema_version: int
    ends_at: int
    window_days: int
    quantity: int
    status: ScheduledSnapshotBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotBudgetStatus) -> bool:
        match self.status:
            case ScheduledSnapshotBudgetStatus.DRAFT:
                return next_ == ScheduledSnapshotBudgetStatus.SUSPENDED
            case ScheduledSnapshotBudgetStatus.PENDING:
                match next_:
                    case ScheduledSnapshotBudgetStatus.SUSPENDED:
                        return True
                return False
            case ScheduledSnapshotBudgetStatus.ACTIVE:
                match next_:
                    case ScheduledSnapshotBudgetStatus.SUSPENDED | ScheduledSnapshotBudgetStatus.CLOSED:
                        return True
                return False
            case ScheduledSnapshotBudgetStatus.SUSPENDED:
                return next_ == ScheduledSnapshotBudgetStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledSnapshotBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.quantity) * float(self.ends_at), 2)

    def copy(self) -> ScheduledSnapshotBudget:
        return ScheduledSnapshotBudget(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            tags=self.tags,
            watermark=self.watermark,
            owner_id=self.owner_id,
            null_ratio=self.null_ratio,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            window_days=self.window_days,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_snapshot_budget(code: str, title: str) -> ScheduledSnapshotBudget:
    """Starts a scheduled snapshot budget in status draft."""
    return ScheduledSnapshotBudget(
        code=code,
        title=title,
        ratio=0.0,
        tags=[],
        watermark=0,
        owner_id="",
        null_ratio=0.0,
        schema_version=0,
        ends_at=0,
        window_days=0,
        quantity=0,
        status=ScheduledSnapshotBudgetStatus.DRAFT,
    )


class ScheduledSnapshotBudgetStore(Protocol):
    """Keeps scheduled snapshot budgets by code."""

    def find(self, code: str) -> ScheduledSnapshotBudget | None: ...

    def save(self, item: ScheduledSnapshotBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSnapshotBudget]: ...


@dataclass
class MemoryScheduledSnapshotBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSnapshotBudget]
    order: list[str]

    def find(self, code: str) -> ScheduledSnapshotBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSnapshotBudget) -> None:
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

    def list(self) -> list[ScheduledSnapshotBudget]:
        out: list[ScheduledSnapshotBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_snapshot_budget_store() -> ScheduledSnapshotBudgetStore:
    return MemoryScheduledSnapshotBudgetStore(items={}, order=[])


@dataclass
class CachedScheduledSnapshotBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSnapshotBudgetStore
    entries: dict[str, ScheduledSnapshotBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSnapshotBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSnapshotBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSnapshotBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSnapshotBudget]:
        return self.inner.list()


def new_cached_scheduled_snapshot_budget_store(
    inner: MemoryScheduledSnapshotBudgetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSnapshotBudgetStore:
    return CachedScheduledSnapshotBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSnapshotBudgetQuery:
    """Selects scheduled snapshot budgets. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSnapshotBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSnapshotBudget]) -> list[ScheduledSnapshotBudget]:
        matched: list[ScheduledSnapshotBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_snapshot_budgets(
    store: ScheduledSnapshotBudgetStore,
    query: ScheduledSnapshotBudgetQuery,
) -> list[ScheduledSnapshotBudget]:
    return query.apply(store.list())


def scheduled_snapshot_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def scheduled_snapshot_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_snapshot_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96351.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96351.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_export_mappings_for_budget(items: list[SeasonalExportMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_scheduled_snapshot_budgets_from_mapping(
    items: list[SeasonalExportMapping],
) -> list[ScheduledSnapshotBudget]:
    out: list[ScheduledSnapshotBudget] = []
    for item in items:
        derived = new_scheduled_snapshot_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_scheduled_snapshot_budget(item: ScheduledSnapshotBudget) -> str:
    return classify_seasonal_export_mapping(item.adjusted_load())
