"""Export rollups: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportRollupStatus(StrEnum):
    """Where a export rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportRollup:
    """One export rollup, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    updated_at: int
    window_days: int
    capacity: int
    model_id: str
    schema_version: int
    status: ExportRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportRollupStatus) -> bool:
        match self.status:
            case ExportRollupStatus.PROPOSED:
                match next_:
                    case ExportRollupStatus.REJECTED:
                        return True
                return False
            case ExportRollupStatus.APPROVED:
                match next_:
                    case ExportRollupStatus.REJECTED | ExportRollupStatus.WITHDRAWN:
                        return True
                return False
            case ExportRollupStatus.REJECTED:
                match next_:
                    case ExportRollupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExportRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_value(self) -> float:
        return round(float(self.capacity) * float(self.window_days), 2)

    def copy(self) -> ExportRollup:
        return ExportRollup(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            updated_at=self.updated_at,
            window_days=self.window_days,
            capacity=self.capacity,
            model_id=self.model_id,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_rollup(code: str, name: str) -> ExportRollup:
    """Starts a export rollup in status proposed."""
    return ExportRollup(
        code=code,
        name=name,
        dataset_id="",
        updated_at=0,
        window_days=0,
        capacity=0,
        model_id="",
        schema_version=0,
        status=ExportRollupStatus.PROPOSED,
    )


class ExportRollupStore(Protocol):
    """Keeps export rollups by code."""

    def find(self, code: str) -> ExportRollup | None: ...

    def save(self, item: ExportRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportRollup]: ...


@dataclass
class MemoryExportRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportRollup]
    order: list[str]

    def find(self, code: str) -> ExportRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportRollup) -> None:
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

    def list(self) -> list[ExportRollup]:
        out: list[ExportRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_rollup_store() -> ExportRollupStore:
    return MemoryExportRollupStore(items={}, order=[])


@dataclass
class CachedExportRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportRollupStore
    entries: dict[str, ExportRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportRollup]:
        return self.inner.list()


def new_cached_export_rollup_store(inner: MemoryExportRollupStore, ttl: int, clock: Clock) -> ExportRollupStore:
    return CachedExportRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportRollupQuery:
    """Selects export rollups. Empty fields match all."""

    name: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportRollup]) -> list[ExportRollup]:
        matched: list[ExportRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_rollups(store: ExportRollupStore, query: ExportRollupQuery) -> list[ExportRollup]:
    return query.apply(store.list())


@dataclass
class ExportRollupView:
    """How screens and exports show a export rollup."""

    code: str
    name: str
    dataset_id_text: str
    updated_at: str
    window_days: str
    capacity_text: str
    model_id: str
    schema_version: str
    status_label: str


def to_export_rollup_view(item: ExportRollup) -> ExportRollupView:
    return ExportRollupView(
        code=item.code,
        name=item.name,
        dataset_id_text=item.dataset_id,
        updated_at=str(item.updated_at),
        window_days=str(item.window_days),
        capacity_text=str(item.capacity),
        model_id=truncate(item.model_id, 120),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_export_rollup_views(items: list[ExportRollup]) -> list[ExportRollupView]:
    views: list[ExportRollupView] = []
    for item in items:
        views.append(to_export_rollup_view(item))
    return views


def sum_export_rollup_view(view: ExportRollupView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_window_days = int(view.window_days)
    parsed_capacity = int(view.capacity_text)
    return float(parsed_updated_at) + float(parsed_window_days) + float(parsed_capacity)


@dataclass
class ExportRollupReport:
    """Totals of export rollups by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_export_rollup_report(title: str, items: list[ExportRollup], clock: Clock) -> ExportRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ExportRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_export_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_export_rollup(score: float) -> str:
    """Names the band a export rollup score falls in."""
    if score < 2.4:
        return "low"
    if score < 27.5:
        return "high"
    if score < 45.6:
        return "medium"
    if score < 66.1:
        return "minimal"
    return "ok"


def export_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def export_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20699.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20699.0:
            break
        spent += amount
        accepted += 1
    return accepted
