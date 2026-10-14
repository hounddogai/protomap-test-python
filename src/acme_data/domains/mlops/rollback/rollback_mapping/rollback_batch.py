"""Rollback batches: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollbackBatchStatus(StrEnum):
    """Where a rollback batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollbackBatch:
    """A rollback batch. Its code is unique within a tenant."""

    code: str
    title: str
    freshness_hours: int
    attempts: int
    priority: int
    accuracy: float
    category: str
    status: RollbackBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollbackBatchStatus) -> bool:
        match self.status:
            case RollbackBatchStatus.OPEN:
                return next_ == RollbackBatchStatus.ARCHIVED
            case RollbackBatchStatus.IN_REVIEW:
                return next_ == RollbackBatchStatus.ARCHIVED
            case RollbackBatchStatus.RESOLVED:
                return next_ == RollbackBatchStatus.REOPENED or next_ == RollbackBatchStatus.ARCHIVED
            case RollbackBatchStatus.REOPENED:
                match next_:
                    case RollbackBatchStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rollback batch'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.priority) * float(self.attempts), 2)

    def copy(self) -> RollbackBatch:
        return RollbackBatch(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            priority=self.priority,
            accuracy=self.accuracy,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rollback_batch(code: str, title: str) -> RollbackBatch:
    """Starts a rollback batch in status open."""
    return RollbackBatch(
        code=code,
        title=title,
        freshness_hours=0,
        attempts=0,
        priority=0,
        accuracy=0.0,
        category="",
        status=RollbackBatchStatus.OPEN,
    )


class RollbackBatchStore(Protocol):
    """Keeps rollback batches by code."""

    def find(self, code: str) -> RollbackBatch | None: ...

    def save(self, item: RollbackBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackBatch]: ...


@dataclass
class MemoryRollbackBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackBatch]
    order: list[str]

    def find(self, code: str) -> RollbackBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackBatch) -> None:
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

    def list(self) -> list[RollbackBatch]:
        out: list[RollbackBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_batch_store() -> RollbackBatchStore:
    return MemoryRollbackBatchStore(items={}, order=[])


@dataclass
class CachedRollbackBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackBatchStore
    entries: dict[str, RollbackBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackBatch]:
        return self.inner.list()


def new_cached_rollback_batch_store(inner: MemoryRollbackBatchStore, ttl: int, clock: Clock) -> RollbackBatchStore:
    return CachedRollbackBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackBatchQuery:
    """Selects rollback batches. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackBatch) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackBatch]) -> list[RollbackBatch]:
        matched: list[RollbackBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_batches(store: RollbackBatchStore, query: RollbackBatchQuery) -> list[RollbackBatch]:
    return query.apply(store.list())


class RollbackBatchModifier(Protocol):
    """One step of the rollback batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackBatch, value: float) -> float: ...


@dataclass
class FlaggedRollbackBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollbackBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackBatchPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: RollbackBatch, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumRollbackBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollbackBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollbackBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollbackBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollbackBatchEngine:
    """Runs the rollback batch steps in order and keeps a trace of each."""

    steps: list[RollbackBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollbackBatch) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollbackBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rollback_batch_engine(flags: Registry) -> RollbackBatchEngine:
    return RollbackBatchEngine(
        steps=[FlaggedRollbackBatchAdjuster(flags=flags, flag="rollback-batch-legacy", percent=5.7), RollbackBatchPriorityOffsetAdjuster(weight=1.41), MinimumRollbackBatchAdjuster(minimum=11.2), CapRollbackBatchAdjuster(cap=45427.0), TieredRollbackBatchAdjuster(bounds=[5501.0, 7458.0, 7513.0], rates=[1.07, 0.89, 1.03])],
        trace=[],
        floor=2.5,
        ceiling=10835.3,
    )


@dataclass
class RollbackBatchView:
    """How screens and exports show a rollback batch."""

    code: str
    title: str
    freshness_hours: str
    attempts: str
    priority: str
    accuracy: str
    category: str
    status_label: str


def to_rollback_batch_view(item: RollbackBatch) -> RollbackBatchView:
    return RollbackBatchView(
        code=item.code,
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        attempts=str(item.attempts),
        priority=str(item.priority),
        accuracy=format(item.accuracy, ".2f"),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_batch_views(items: list[RollbackBatch]) -> list[RollbackBatchView]:
    views: list[RollbackBatchView] = []
    for item in items:
        views.append(to_rollback_batch_view(item))
    return views


def sum_rollback_batch_view(view: RollbackBatchView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_attempts = int(view.attempts)
    parsed_priority = int(view.priority)
    return float(parsed_freshness_hours) + float(parsed_attempts) + float(parsed_priority)


@dataclass
class RollbackBatchReport:
    """Totals of rollback batches by category."""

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


def build_rollback_batch_report(title: str, items: list[RollbackBatch], clock: Clock) -> RollbackBatchReport:
    groups: dict[str, list[RollbackBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollbackBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return RollbackBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rollback_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_rollback_batch(score: float) -> str:
    """Names the band a rollback batch score falls in."""
    if score < 13.4:
        return "minimal"
    if score < 44.4:
        return "high"
    if score < 76.0:
        return "medium"
    if score < 77.7:
        return "critical"
    return "watch"
