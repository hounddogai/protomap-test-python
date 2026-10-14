"""Scheduled cache entry assignments: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledCacheEntryAssignmentStatus(StrEnum):
    """Where a scheduled cache entry assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledCacheEntryAssignment:
    """The record of a scheduled cache entry assignment and its current status."""

    code: str
    name: str
    segment: str
    batch_size: int
    label: str
    duration_minutes: int
    status: ScheduledCacheEntryAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCacheEntryAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCacheEntryAssignmentStatus) -> bool:
        match self.status:
            case ScheduledCacheEntryAssignmentStatus.DRAFT:
                return next_ == ScheduledCacheEntryAssignmentStatus.PENDING or next_ == ScheduledCacheEntryAssignmentStatus.CLOSED
            case ScheduledCacheEntryAssignmentStatus.PENDING:
                return next_ == ScheduledCacheEntryAssignmentStatus.ACTIVE or next_ == ScheduledCacheEntryAssignmentStatus.CLOSED
            case ScheduledCacheEntryAssignmentStatus.ACTIVE:
                match next_:
                    case ScheduledCacheEntryAssignmentStatus.CLOSED:
                        return True
                return False
            case ScheduledCacheEntryAssignmentStatus.SUSPENDED:
                match next_:
                    case ScheduledCacheEntryAssignmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCacheEntryAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cache entry assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled cache entry assignment'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.duration_minutes) + float(self.batch_size), 2)

    def copy(self) -> ScheduledCacheEntryAssignment:
        return ScheduledCacheEntryAssignment(
            code=self.code,
            name=self.name,
            segment=self.segment,
            batch_size=self.batch_size,
            label=self.label,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_cache_entry_assignment(code: str, name: str) -> ScheduledCacheEntryAssignment:
    """Starts a scheduled cache entry assignment in status draft."""
    return ScheduledCacheEntryAssignment(
        code=code,
        name=name,
        segment="",
        batch_size=0,
        label="",
        duration_minutes=0,
        status=ScheduledCacheEntryAssignmentStatus.DRAFT,
    )


class ScheduledCacheEntryAssignmentStore(Protocol):
    """Keeps scheduled cache entry assignments by code."""

    def find(self, code: str) -> ScheduledCacheEntryAssignment | None: ...

    def save(self, item: ScheduledCacheEntryAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCacheEntryAssignment]: ...


@dataclass
class MemoryScheduledCacheEntryAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCacheEntryAssignment]
    order: list[str]

    def find(self, code: str) -> ScheduledCacheEntryAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCacheEntryAssignment) -> None:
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

    def list(self) -> list[ScheduledCacheEntryAssignment]:
        out: list[ScheduledCacheEntryAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cache_entry_assignment_store() -> ScheduledCacheEntryAssignmentStore:
    return MemoryScheduledCacheEntryAssignmentStore(items={}, order=[])


@dataclass
class CachedScheduledCacheEntryAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCacheEntryAssignmentStore
    entries: dict[str, ScheduledCacheEntryAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCacheEntryAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCacheEntryAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCacheEntryAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCacheEntryAssignment]:
        return self.inner.list()


def new_cached_scheduled_cache_entry_assignment_store(
    inner: MemoryScheduledCacheEntryAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCacheEntryAssignmentStore:
    return CachedScheduledCacheEntryAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCacheEntryAssignmentQuery:
    """Selects scheduled cache entry assignments. Empty fields match all."""

    segment: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCacheEntryAssignment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCacheEntryAssignment]) -> list[ScheduledCacheEntryAssignment]:
        matched: list[ScheduledCacheEntryAssignment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cache_entry_assignments(
    store: ScheduledCacheEntryAssignmentStore,
    query: ScheduledCacheEntryAssignmentQuery,
) -> list[ScheduledCacheEntryAssignment]:
    return query.apply(store.list())


@dataclass
class ScheduledCacheEntryAssignmentView:
    """How screens and exports show a scheduled cache entry assignment."""

    code: str
    name: str
    segment_text: str
    batch_size: str
    label_text: str
    duration_minutes_text: str
    status_label: str


def to_scheduled_cache_entry_assignment_view(
    item: ScheduledCacheEntryAssignment,
) -> ScheduledCacheEntryAssignmentView:
    return ScheduledCacheEntryAssignmentView(
        code=item.code,
        name=item.name,
        segment_text=item.segment,
        batch_size=str(item.batch_size),
        label_text=truncate(item.label, 40),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cache_entry_assignment_views(
    items: list[ScheduledCacheEntryAssignment],
) -> list[ScheduledCacheEntryAssignmentView]:
    views: list[ScheduledCacheEntryAssignmentView] = []
    for item in items:
        views.append(to_scheduled_cache_entry_assignment_view(item))
    return views


def sum_scheduled_cache_entry_assignment_view(view: ScheduledCacheEntryAssignmentView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_batch_size) + float(parsed_duration_minutes)


@dataclass
class ScheduledCacheEntryAssignmentReport:
    """Totals of scheduled cache entry assignments by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_scheduled_cache_entry_assignment_report(
    title: str,
    items: list[ScheduledCacheEntryAssignment],
    clock: Clock,
) -> ScheduledCacheEntryAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledCacheEntryAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_cache_entry_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_scheduled_cache_entry_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-cache-entry-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_scheduled_cache_entry_assignment(score: float) -> str:
    """Names the band a scheduled cache entry assignment score falls in."""
    if score < 21.1:
        return "elevated"
    if score < 30.1:
        return "medium"
    if score < 45.9:
        return "watch"
    if score < 87.2:
        return "critical"
    return "ok"


def normalize_scheduled_cache_entry_assignment_code(code: str) -> str:
    """Puts a scheduled cache entry assignment code in its canonical SCEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCEA-"):
        return clean
    return f"SCEA-{clean.replace(' ', '-')}"
