"""Weighted replay exceptions: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedReplayExceptionStatus(StrEnum):
    """Where a weighted replay exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedReplayException:
    """The record of a weighted replay exception and its current status."""

    code: str
    name: str
    maximum: float
    partition: str
    pinned: bool
    notes: str
    version: int
    capacity: int
    window_days: int
    grace_days: int
    model_id: str
    status: WeightedReplayExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedReplayExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedReplayExceptionStatus) -> bool:
        match self.status:
            case WeightedReplayExceptionStatus.PLANNED:
                return next_ == WeightedReplayExceptionStatus.IN_PROGRESS
            case WeightedReplayExceptionStatus.SCHEDULED:
                match next_:
                    case WeightedReplayExceptionStatus.CANCELLED:
                        return True
                return False
            case WeightedReplayExceptionStatus.IN_PROGRESS:
                match next_:
                    case WeightedReplayExceptionStatus.COMPLETED | WeightedReplayExceptionStatus.CANCELLED:
                        return True
                return False
            case WeightedReplayExceptionStatus.COMPLETED:
                match next_:
                    case WeightedReplayExceptionStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedReplayExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted replay exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.maximum * float(self.window_days), 2)

    def copy(self) -> WeightedReplayException:
        return WeightedReplayException(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            partition=self.partition,
            pinned=self.pinned,
            notes=self.notes,
            version=self.version,
            capacity=self.capacity,
            window_days=self.window_days,
            grace_days=self.grace_days,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_replay_exception(code: str, name: str) -> WeightedReplayException:
    """Starts a weighted replay exception in status planned."""
    return WeightedReplayException(
        code=code,
        name=name,
        maximum=0.0,
        partition="",
        pinned=False,
        notes="",
        version=0,
        capacity=0,
        window_days=0,
        grace_days=0,
        model_id="",
        status=WeightedReplayExceptionStatus.PLANNED,
    )


class WeightedReplayExceptionStore(Protocol):
    """Keeps weighted replay exceptions by code."""

    def find(self, code: str) -> WeightedReplayException | None: ...

    def save(self, item: WeightedReplayException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedReplayException]: ...


@dataclass
class MemoryWeightedReplayExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedReplayException]
    order: list[str]

    def find(self, code: str) -> WeightedReplayException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedReplayException) -> None:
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

    def list(self) -> list[WeightedReplayException]:
        out: list[WeightedReplayException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_replay_exception_store() -> WeightedReplayExceptionStore:
    return MemoryWeightedReplayExceptionStore(items={}, order=[])


@dataclass
class CachedWeightedReplayExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedReplayExceptionStore
    entries: dict[str, WeightedReplayException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedReplayException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedReplayException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedReplayException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedReplayException]:
        return self.inner.list()


def new_cached_weighted_replay_exception_store(
    inner: MemoryWeightedReplayExceptionStore,
    ttl: int,
    clock: Clock,
) -> WeightedReplayExceptionStore:
    return CachedWeightedReplayExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedReplayExceptionQuery:
    """Selects weighted replay exceptions. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedReplayException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedReplayException]) -> list[WeightedReplayException]:
        matched: list[WeightedReplayException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_replay_exceptions(
    store: WeightedReplayExceptionStore,
    query: WeightedReplayExceptionQuery,
) -> list[WeightedReplayException]:
    return query.apply(store.list())


@dataclass
class WeightedReplayExceptionReport:
    """Totals of weighted replay exceptions by name."""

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


def build_weighted_replay_exception_report(
    title: str,
    items: list[WeightedReplayException],
    clock: Clock,
) -> WeightedReplayExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedReplayExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_replay_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_weighted_replay_exception_code(code: str) -> str:
    """Puts a weighted replay exception code in its canonical WRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WRE-"):
        return clean
    return f"WRE-{clean.replace(' ', '-')}"


def weighted_replay_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97608.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97608.0:
            break
        spent += amount
        accepted += 1
    return accepted
