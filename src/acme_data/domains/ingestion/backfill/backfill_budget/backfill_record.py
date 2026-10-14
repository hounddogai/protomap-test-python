"""Backfill records: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillRecordStatus(StrEnum):
    """Where a backfill record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BackfillRecord:
    """A backfill record as the backfill team keeps it."""

    code: str
    label: str
    ceiling: float
    description: str
    starts_at: int
    source: str
    capacity: int
    status: BackfillRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BackfillRecordStatus) -> bool:
        match self.status:
            case BackfillRecordStatus.OPEN:
                return next_ == BackfillRecordStatus.REOPENED or next_ == BackfillRecordStatus.ARCHIVED
            case BackfillRecordStatus.IN_REVIEW:
                match next_:
                    case BackfillRecordStatus.RESOLVED | BackfillRecordStatus.REOPENED:
                        return True
                return False
            case BackfillRecordStatus.RESOLVED:
                return next_ == BackfillRecordStatus.ARCHIVED
            case BackfillRecordStatus.REOPENED:
                return next_ == BackfillRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: BackfillRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'backfill record'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.ceiling - float(self.capacity), 2)

    def copy(self) -> BackfillRecord:
        return BackfillRecord(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            description=self.description,
            starts_at=self.starts_at,
            source=self.source,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_backfill_record(code: str, label: str) -> BackfillRecord:
    """Starts a backfill record in status open."""
    return BackfillRecord(
        code=code,
        label=label,
        ceiling=0.0,
        description="",
        starts_at=0,
        source="",
        capacity=0,
        status=BackfillRecordStatus.OPEN,
    )


class BackfillRecordStore(Protocol):
    """Keeps backfill records by code."""

    def find(self, code: str) -> BackfillRecord | None: ...

    def save(self, item: BackfillRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillRecord]: ...


@dataclass
class MemoryBackfillRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillRecord]
    order: list[str]

    def find(self, code: str) -> BackfillRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillRecord) -> None:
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

    def list(self) -> list[BackfillRecord]:
        out: list[BackfillRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_record_store() -> BackfillRecordStore:
    return MemoryBackfillRecordStore(items={}, order=[])


@dataclass
class CachedBackfillRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillRecordStore
    entries: dict[str, BackfillRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillRecord]:
        return self.inner.list()


def new_cached_backfill_record_store(
    inner: MemoryBackfillRecordStore,
    ttl: int,
    clock: Clock,
) -> BackfillRecordStore:
    return CachedBackfillRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillRecordQuery:
    """Selects backfill records. Empty fields match all."""

    source: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillRecord) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillRecord]) -> list[BackfillRecord]:
        matched: list[BackfillRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_records(store: BackfillRecordStore, query: BackfillRecordQuery) -> list[BackfillRecord]:
    return query.apply(store.list())


class BackfillRecordModifier(Protocol):
    """One step of the backfill record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillRecord, value: float) -> float: ...


@dataclass
class MinimumBackfillRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBackfillRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBackfillRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BackfillRecordEngine:
    """Runs the backfill record steps in order and keeps a trace of each."""

    steps: list[BackfillRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BackfillRecord) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_backfill_record_engine() -> BackfillRecordEngine:
    return BackfillRecordEngine(
        steps=[MinimumBackfillRecordAdjuster(minimum=13.2), TieredBackfillRecordAdjuster(bounds=[2226.0, 3740.0, 5087.0], rates=[0.9, 0.92, 0.99]), RoundingBackfillRecordAdjuster(step=1.0)],
        trace=[],
        floor=1.0,
        ceiling=96853.7,
    )


@dataclass
class BackfillRecordView:
    """How screens and exports show a backfill record."""

    code_text: str
    label: str
    ceiling: str
    description: str
    starts_at: str
    source: str
    capacity: str
    status_label: str


def to_backfill_record_view(item: BackfillRecord) -> BackfillRecordView:
    return BackfillRecordView(
        code_text=item.code,
        label=item.label,
        ceiling=format(item.ceiling, ".2f"),
        description=truncate(item.description, 80),
        starts_at=str(item.starts_at),
        source=item.source,
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_record_views(items: list[BackfillRecord]) -> list[BackfillRecordView]:
    views: list[BackfillRecordView] = []
    for item in items:
        views.append(to_backfill_record_view(item))
    return views


def sum_backfill_record_view(view: BackfillRecordView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_starts_at = int(view.starts_at)
    parsed_capacity = int(view.capacity)
    return parsed_ceiling + float(parsed_starts_at) + float(parsed_capacity)


@dataclass
class BackfillRecordReport:
    """Totals of backfill records by source."""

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


def build_backfill_record_report(title: str, items: list[BackfillRecord], clock: Clock) -> BackfillRecordReport:
    groups: dict[str, list[BackfillRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return BackfillRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def backfill_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92486.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92486.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_backfill_record(score: float) -> str:
    """Names the band a backfill record score falls in."""
    if score < 11.6:
        return "high"
    if score < 73.7:
        return "watch"
    return "medium"


def backfill_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
