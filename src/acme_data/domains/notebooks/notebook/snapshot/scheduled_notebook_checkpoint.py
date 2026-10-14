"""Scheduled notebook checkpoints: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledNotebookCheckpointStatus(StrEnum):
    """Where a scheduled notebook checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledNotebookCheckpoint:
    """One scheduled notebook checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    null_ratio: float
    category: str
    source: str
    duration_minutes: int
    notes: str
    unit: str
    weight: float
    status: ScheduledNotebookCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledNotebookCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledNotebookCheckpointStatus) -> bool:
        match self.status:
            case ScheduledNotebookCheckpointStatus.PROPOSED:
                match next_:
                    case ScheduledNotebookCheckpointStatus.REJECTED | ScheduledNotebookCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledNotebookCheckpointStatus.APPROVED:
                match next_:
                    case ScheduledNotebookCheckpointStatus.REJECTED | ScheduledNotebookCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case ScheduledNotebookCheckpointStatus.REJECTED:
                match next_:
                    case ScheduledNotebookCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledNotebookCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled notebook checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_load(self) -> float:
        return round(self.weight * self.null_ratio, 2)

    def copy(self) -> ScheduledNotebookCheckpoint:
        return ScheduledNotebookCheckpoint(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            null_ratio=self.null_ratio,
            category=self.category,
            source=self.source,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            unit=self.unit,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_notebook_checkpoint(code: str, label: str) -> ScheduledNotebookCheckpoint:
    """Starts a scheduled notebook checkpoint in status proposed."""
    return ScheduledNotebookCheckpoint(
        code=code,
        label=label,
        floor_value=0.0,
        null_ratio=0.0,
        category="",
        source="",
        duration_minutes=0,
        notes="",
        unit="",
        weight=0.0,
        status=ScheduledNotebookCheckpointStatus.PROPOSED,
    )


class ScheduledNotebookCheckpointStore(Protocol):
    """Keeps scheduled notebook checkpoints by code."""

    def find(self, code: str) -> ScheduledNotebookCheckpoint | None: ...

    def save(self, item: ScheduledNotebookCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledNotebookCheckpoint]: ...


@dataclass
class MemoryScheduledNotebookCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledNotebookCheckpoint]
    order: list[str]

    def find(self, code: str) -> ScheduledNotebookCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledNotebookCheckpoint) -> None:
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

    def list(self) -> list[ScheduledNotebookCheckpoint]:
        out: list[ScheduledNotebookCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_notebook_checkpoint_store() -> ScheduledNotebookCheckpointStore:
    return MemoryScheduledNotebookCheckpointStore(items={}, order=[])


@dataclass
class CachedScheduledNotebookCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledNotebookCheckpointStore
    entries: dict[str, ScheduledNotebookCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledNotebookCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledNotebookCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledNotebookCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledNotebookCheckpoint]:
        return self.inner.list()


def new_cached_scheduled_notebook_checkpoint_store(
    inner: MemoryScheduledNotebookCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ScheduledNotebookCheckpointStore:
    return CachedScheduledNotebookCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledNotebookCheckpointQuery:
    """Selects scheduled notebook checkpoints. Empty fields match all."""

    category: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledNotebookCheckpoint) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledNotebookCheckpoint]) -> list[ScheduledNotebookCheckpoint]:
        matched: list[ScheduledNotebookCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_notebook_checkpoints(
    store: ScheduledNotebookCheckpointStore,
    query: ScheduledNotebookCheckpointQuery,
) -> list[ScheduledNotebookCheckpoint]:
    return query.apply(store.list())


@dataclass
class ScheduledNotebookCheckpointReport:
    """Totals of scheduled notebook checkpoints by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_scheduled_notebook_checkpoint_report(
    title: str,
    items: list[ScheduledNotebookCheckpoint],
    clock: Clock,
) -> ScheduledNotebookCheckpointReport:
    groups: dict[str, list[ScheduledNotebookCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledNotebookCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return ScheduledNotebookCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_notebook_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def scheduled_notebook_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
