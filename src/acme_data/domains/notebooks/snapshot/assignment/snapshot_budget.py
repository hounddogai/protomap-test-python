"""Snapshot budgets: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotBudgetStatus(StrEnum):
    """Where a snapshot budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SnapshotBudget:
    """A snapshot budget. Its code is unique within a tenant."""

    code: str
    label: str
    partition: str
    expires_at: int
    tags: list[str]
    status: SnapshotBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotBudgetStatus) -> bool:
        match self.status:
            case SnapshotBudgetStatus.CREATED:
                match next_:
                    case SnapshotBudgetStatus.VALIDATED | SnapshotBudgetStatus.RETIRED:
                        return True
                return False
            case SnapshotBudgetStatus.VALIDATED:
                return next_ == SnapshotBudgetStatus.PUBLISHED or next_ == SnapshotBudgetStatus.RETIRED
            case SnapshotBudgetStatus.PUBLISHED:
                match next_:
                    case SnapshotBudgetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> SnapshotBudget:
        return SnapshotBudget(
            code=self.code,
            label=self.label,
            partition=self.partition,
            expires_at=self.expires_at,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_snapshot_budget(code: str, label: str) -> SnapshotBudget:
    """Starts a snapshot budget in status created."""
    return SnapshotBudget(
        code=code,
        label=label,
        partition="",
        expires_at=0,
        tags=[],
        status=SnapshotBudgetStatus.CREATED,
    )


class SnapshotBudgetStore(Protocol):
    """Keeps snapshot budgets by code."""

    def find(self, code: str) -> SnapshotBudget | None: ...

    def save(self, item: SnapshotBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotBudget]: ...


@dataclass
class MemorySnapshotBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotBudget]
    order: list[str]

    def find(self, code: str) -> SnapshotBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotBudget) -> None:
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

    def list(self) -> list[SnapshotBudget]:
        out: list[SnapshotBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_budget_store() -> SnapshotBudgetStore:
    return MemorySnapshotBudgetStore(items={}, order=[])


@dataclass
class CachedSnapshotBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotBudgetStore
    entries: dict[str, SnapshotBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotBudget]:
        return self.inner.list()


def new_cached_snapshot_budget_store(
    inner: MemorySnapshotBudgetStore,
    ttl: int,
    clock: Clock,
) -> SnapshotBudgetStore:
    return CachedSnapshotBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotBudgetQuery:
    """Selects snapshot budgets. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotBudget]) -> list[SnapshotBudget]:
        matched: list[SnapshotBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_budgets(store: SnapshotBudgetStore, query: SnapshotBudgetQuery) -> list[SnapshotBudget]:
    return query.apply(store.list())


@dataclass
class SnapshotBudgetReport:
    """Totals of snapshot budgets by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_snapshot_budget_report(title: str, items: list[SnapshotBudget], clock: Clock) -> SnapshotBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_snapshot_budget_code(code: str) -> str:
    """Puts a snapshot budget code in its canonical SB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SB-"):
        return clean
    return f"SB-{clean.replace(' ', '-')}"


def snapshot_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
