"""View summaries: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewSummaryStatus(StrEnum):
    """Where a view summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ViewSummary:
    """A view summary as the view team keeps it."""

    code: str
    name: str
    notes: str
    freshness_hours: int
    archived: bool
    ratio: float
    drift: float
    created_at: int
    label: str
    status: ViewSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ViewSummaryStatus) -> bool:
        match self.status:
            case ViewSummaryStatus.REQUESTED:
                match next_:
                    case ViewSummaryStatus.REVOKED | ViewSummaryStatus.EXPIRED:
                        return True
                return False
            case ViewSummaryStatus.GRANTED:
                match next_:
                    case ViewSummaryStatus.REVOKED:
                        return True
                return False
            case ViewSummaryStatus.REVOKED:
                match next_:
                    case ViewSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'view summary'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.freshness_hours) - float(self.created_at), 2)

    def copy(self) -> ViewSummary:
        return ViewSummary(
            code=self.code,
            name=self.name,
            notes=self.notes,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            ratio=self.ratio,
            drift=self.drift,
            created_at=self.created_at,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_summary(code: str, name: str) -> ViewSummary:
    """Starts a view summary in status requested."""
    return ViewSummary(
        code=code,
        name=name,
        notes="",
        freshness_hours=0,
        archived=False,
        ratio=0.0,
        drift=0.0,
        created_at=0,
        label="",
        status=ViewSummaryStatus.REQUESTED,
    )


class ViewSummaryStore(Protocol):
    """Keeps view summaries by code."""

    def find(self, code: str) -> ViewSummary | None: ...

    def save(self, item: ViewSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewSummary]: ...


@dataclass
class MemoryViewSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewSummary]
    order: list[str]

    def find(self, code: str) -> ViewSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewSummary) -> None:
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

    def list(self) -> list[ViewSummary]:
        out: list[ViewSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_summary_store() -> ViewSummaryStore:
    return MemoryViewSummaryStore(items={}, order=[])


@dataclass
class CachedViewSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewSummaryStore
    entries: dict[str, ViewSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewSummary]:
        return self.inner.list()


def new_cached_view_summary_store(inner: MemoryViewSummaryStore, ttl: int, clock: Clock) -> ViewSummaryStore:
    return CachedViewSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewSummaryQuery:
    """Selects view summaries. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewSummary]) -> list[ViewSummary]:
        matched: list[ViewSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_summaries(store: ViewSummaryStore, query: ViewSummaryQuery) -> list[ViewSummary]:
    return query.apply(store.list())


@dataclass
class ViewSummaryReport:
    """Totals of view summaries by name."""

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


def build_view_summary_report(title: str, items: list[ViewSummary], clock: Clock) -> ViewSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ViewSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_view_summary(score: float) -> str:
    """Names the band a view summary score falls in."""
    if score < 15.6:
        return "elevated"
    if score < 37.9:
        return "low"
    return "minimal"


def view_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_view_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
