"""Backfill batches: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillBatchStatus(StrEnum):
    """Where a backfill batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BackfillBatch:
    """A backfill batch as the backfill team keeps it."""

    code: str
    title: str
    ends_at: int
    unit: str
    column: str
    owner_team: str
    attributes: dict[str, str]
    currency: str
    status: BackfillBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BackfillBatchStatus) -> bool:
        match self.status:
            case BackfillBatchStatus.OPEN:
                return next_ == BackfillBatchStatus.REOPENED or next_ == BackfillBatchStatus.ARCHIVED
            case BackfillBatchStatus.IN_REVIEW:
                match next_:
                    case BackfillBatchStatus.REOPENED | BackfillBatchStatus.ARCHIVED:
                        return True
                return False
            case BackfillBatchStatus.RESOLVED:
                return next_ == BackfillBatchStatus.REOPENED or next_ == BackfillBatchStatus.ARCHIVED
            case BackfillBatchStatus.REOPENED:
                return next_ == BackfillBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: BackfillBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> BackfillBatch:
        return BackfillBatch(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            unit=self.unit,
            column=self.column,
            owner_team=self.owner_team,
            attributes=self.attributes,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_backfill_batch(code: str, title: str) -> BackfillBatch:
    """Starts a backfill batch in status open."""
    return BackfillBatch(
        code=code,
        title=title,
        ends_at=0,
        unit="",
        column="",
        owner_team="",
        attributes={},
        currency="",
        status=BackfillBatchStatus.OPEN,
    )


class BackfillBatchStore(Protocol):
    """Keeps backfill batches by code."""

    def find(self, code: str) -> BackfillBatch | None: ...

    def save(self, item: BackfillBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillBatch]: ...


@dataclass
class MemoryBackfillBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillBatch]
    order: list[str]

    def find(self, code: str) -> BackfillBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillBatch) -> None:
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

    def list(self) -> list[BackfillBatch]:
        out: list[BackfillBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_batch_store() -> BackfillBatchStore:
    return MemoryBackfillBatchStore(items={}, order=[])


@dataclass
class CachedBackfillBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillBatchStore
    entries: dict[str, BackfillBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillBatch]:
        return self.inner.list()


def new_cached_backfill_batch_store(inner: MemoryBackfillBatchStore, ttl: int, clock: Clock) -> BackfillBatchStore:
    return CachedBackfillBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillBatchQuery:
    """Selects backfill batches. Empty fields match all."""

    unit: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillBatch) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillBatch]) -> list[BackfillBatch]:
        matched: list[BackfillBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_batches(store: BackfillBatchStore, query: BackfillBatchQuery) -> list[BackfillBatch]:
    return query.apply(store.list())


@dataclass
class BackfillBatchReport:
    """Totals of backfill batches by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_backfill_batch_report(title: str, items: list[BackfillBatch], clock: Clock) -> BackfillBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BackfillBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_backfill_batch_code(code: str) -> str:
    """Puts a backfill batch code in its canonical BB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BB-"):
        return clean
    return f"BB-{clean.replace(' ', '-')}"


def backfill_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_backfill_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def backfill_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76214.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76214.0:
            break
        spent += amount
        accepted += 1
    return accepted
