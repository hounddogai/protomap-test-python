"""Global backfill budgets: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalBackfillBudgetStatus(StrEnum):
    """Where a global backfill budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalBackfillBudget:
    """A global backfill budget as the backfill team keeps it."""

    code: str
    name: str
    column: str
    duration_minutes: int
    checksum: str
    starts_at: int
    source: str
    ceiling: float
    reviewer: str
    version: int
    rate: float
    status: GlobalBackfillBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBackfillBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalBackfillBudgetStatus) -> bool:
        match self.status:
            case GlobalBackfillBudgetStatus.IDLE:
                match next_:
                    case GlobalBackfillBudgetStatus.DRAINING:
                        return True
                return False
            case GlobalBackfillBudgetStatus.WARMING:
                match next_:
                    case GlobalBackfillBudgetStatus.DRAINING:
                        return True
                return False
            case GlobalBackfillBudgetStatus.READY:
                match next_:
                    case GlobalBackfillBudgetStatus.DRAINING | GlobalBackfillBudgetStatus.STOPPED:
                        return True
                return False
            case GlobalBackfillBudgetStatus.DRAINING:
                return next_ == GlobalBackfillBudgetStatus.STOPPED
        return False

    def move_to(self, next_: GlobalBackfillBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global backfill budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'global backfill budget'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.ceiling * float(self.duration_minutes), 2)

    def copy(self) -> GlobalBackfillBudget:
        return GlobalBackfillBudget(
            code=self.code,
            name=self.name,
            column=self.column,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            starts_at=self.starts_at,
            source=self.source,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            version=self.version,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_backfill_budget(code: str, name: str) -> GlobalBackfillBudget:
    """Starts a global backfill budget in status idle."""
    return GlobalBackfillBudget(
        code=code,
        name=name,
        column="",
        duration_minutes=0,
        checksum="",
        starts_at=0,
        source="",
        ceiling=0.0,
        reviewer="",
        version=0,
        rate=0.0,
        status=GlobalBackfillBudgetStatus.IDLE,
    )


class GlobalBackfillBudgetStore(Protocol):
    """Keeps global backfill budgets by code."""

    def find(self, code: str) -> GlobalBackfillBudget | None: ...

    def save(self, item: GlobalBackfillBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBackfillBudget]: ...


@dataclass
class MemoryGlobalBackfillBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBackfillBudget]
    order: list[str]

    def find(self, code: str) -> GlobalBackfillBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBackfillBudget) -> None:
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

    def list(self) -> list[GlobalBackfillBudget]:
        out: list[GlobalBackfillBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_backfill_budget_store() -> GlobalBackfillBudgetStore:
    return MemoryGlobalBackfillBudgetStore(items={}, order=[])


@dataclass
class CachedGlobalBackfillBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBackfillBudgetStore
    entries: dict[str, GlobalBackfillBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBackfillBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBackfillBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBackfillBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBackfillBudget]:
        return self.inner.list()


def new_cached_global_backfill_budget_store(
    inner: MemoryGlobalBackfillBudgetStore,
    ttl: int,
    clock: Clock,
) -> GlobalBackfillBudgetStore:
    return CachedGlobalBackfillBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalBackfillBudgetQuery:
    """Selects global backfill budgets. Empty fields match all."""

    source: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBackfillBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBackfillBudget]) -> list[GlobalBackfillBudget]:
        matched: list[GlobalBackfillBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_backfill_budgets(
    store: GlobalBackfillBudgetStore,
    query: GlobalBackfillBudgetQuery,
) -> list[GlobalBackfillBudget]:
    return query.apply(store.list())


@dataclass
class GlobalBackfillBudgetView:
    """How screens and exports show a global backfill budget."""

    code: str
    name_text: str
    column: str
    duration_minutes_text: str
    checksum: str
    starts_at_text: str
    source: str
    ceiling_text: str
    reviewer_text: str
    version: str
    rate: str
    status_label: str


def to_global_backfill_budget_view(item: GlobalBackfillBudget) -> GlobalBackfillBudgetView:
    return GlobalBackfillBudgetView(
        code=truncate(item.code, 120),
        name_text=item.name,
        column=item.column,
        duration_minutes_text=str(item.duration_minutes),
        checksum=item.checksum,
        starts_at_text=str(item.starts_at),
        source=item.source,
        ceiling_text=format(item.ceiling, ".2f"),
        reviewer_text=truncate(item.reviewer, 64),
        version=str(item.version),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_backfill_budget_views(items: list[GlobalBackfillBudget]) -> list[GlobalBackfillBudgetView]:
    views: list[GlobalBackfillBudgetView] = []
    for item in items:
        views.append(to_global_backfill_budget_view(item))
    return views


def sum_global_backfill_budget_view(view: GlobalBackfillBudgetView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_starts_at = int(view.starts_at_text)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_duration_minutes) + float(parsed_starts_at) + parsed_ceiling


@dataclass
class GlobalBackfillBudgetReport:
    """Totals of global backfill budgets by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_global_backfill_budget_report(
    title: str,
    items: list[GlobalBackfillBudget],
    clock: Clock,
) -> GlobalBackfillBudgetReport:
    groups: dict[str, list[GlobalBackfillBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalBackfillBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return GlobalBackfillBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_backfill_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81099.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81099.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_backfill_budget(score: float) -> str:
    """Names the band a global backfill budget score falls in."""
    if score < 42.5:
        return "elevated"
    if score < 53.2:
        return "ok"
    if score < 97.7:
        return "high"
    return "critical"


def global_backfill_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_global_backfill_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
