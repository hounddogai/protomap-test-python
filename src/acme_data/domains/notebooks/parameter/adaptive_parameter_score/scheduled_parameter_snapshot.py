"""Scheduled parameter snapshots: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledParameterSnapshotStatus(StrEnum):
    """Where a scheduled parameter snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledParameterSnapshot:
    """One scheduled parameter snapshot, with what the planners need to act on it."""

    code: str
    name: str
    segment: str
    updated_at: int
    row_count: int
    status: ScheduledParameterSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledParameterSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledParameterSnapshotStatus) -> bool:
        match self.status:
            case ScheduledParameterSnapshotStatus.PLANNED:
                return next_ == ScheduledParameterSnapshotStatus.IN_PROGRESS or next_ == ScheduledParameterSnapshotStatus.COMPLETED
            case ScheduledParameterSnapshotStatus.SCHEDULED:
                return next_ == ScheduledParameterSnapshotStatus.IN_PROGRESS
            case ScheduledParameterSnapshotStatus.IN_PROGRESS:
                match next_:
                    case ScheduledParameterSnapshotStatus.COMPLETED | ScheduledParameterSnapshotStatus.CANCELLED:
                        return True
                return False
            case ScheduledParameterSnapshotStatus.COMPLETED:
                match next_:
                    case ScheduledParameterSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledParameterSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled parameter snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled parameter snapshot'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.updated_at) + float(self.row_count), 2)

    def copy(self) -> ScheduledParameterSnapshot:
        return ScheduledParameterSnapshot(
            code=self.code,
            name=self.name,
            segment=self.segment,
            updated_at=self.updated_at,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_parameter_snapshot(code: str, name: str) -> ScheduledParameterSnapshot:
    """Starts a scheduled parameter snapshot in status planned."""
    return ScheduledParameterSnapshot(
        code=code,
        name=name,
        segment="",
        updated_at=0,
        row_count=0,
        status=ScheduledParameterSnapshotStatus.PLANNED,
    )


class ScheduledParameterSnapshotStore(Protocol):
    """Keeps scheduled parameter snapshots by code."""

    def find(self, code: str) -> ScheduledParameterSnapshot | None: ...

    def save(self, item: ScheduledParameterSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledParameterSnapshot]: ...


@dataclass
class MemoryScheduledParameterSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledParameterSnapshot]
    order: list[str]

    def find(self, code: str) -> ScheduledParameterSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledParameterSnapshot) -> None:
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

    def list(self) -> list[ScheduledParameterSnapshot]:
        out: list[ScheduledParameterSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_parameter_snapshot_store() -> ScheduledParameterSnapshotStore:
    return MemoryScheduledParameterSnapshotStore(items={}, order=[])


@dataclass
class CachedScheduledParameterSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledParameterSnapshotStore
    entries: dict[str, ScheduledParameterSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledParameterSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledParameterSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledParameterSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledParameterSnapshot]:
        return self.inner.list()


def new_cached_scheduled_parameter_snapshot_store(
    inner: MemoryScheduledParameterSnapshotStore,
    ttl: int,
    clock: Clock,
) -> ScheduledParameterSnapshotStore:
    return CachedScheduledParameterSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledParameterSnapshotQuery:
    """Selects scheduled parameter snapshots. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledParameterSnapshot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledParameterSnapshot]) -> list[ScheduledParameterSnapshot]:
        matched: list[ScheduledParameterSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_parameter_snapshots(
    store: ScheduledParameterSnapshotStore,
    query: ScheduledParameterSnapshotQuery,
) -> list[ScheduledParameterSnapshot]:
    return query.apply(store.list())


class ScheduledParameterSnapshotStep(Protocol):
    """One step of the scheduled parameter snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledParameterSnapshot, value: float) -> float: ...


@dataclass
class RoundingScheduledParameterSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledParameterSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledParameterSnapshotUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ScheduledParameterSnapshot, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredScheduledParameterSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledParameterSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledParameterSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledParameterSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledParameterSnapshotEngine:
    """Runs the scheduled parameter snapshot steps in order and keeps a trace of each."""

    steps: list[ScheduledParameterSnapshotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledParameterSnapshot) -> float:
        current = item.weighted_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledParameterSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_parameter_snapshot_engine() -> ScheduledParameterSnapshotEngine:
    return ScheduledParameterSnapshotEngine(
        steps=[RoundingScheduledParameterSnapshotAdjuster(step=0.25), ScheduledParameterSnapshotUpdatedAtOffsetAdjuster(weight=1.94), TieredScheduledParameterSnapshotAdjuster(bounds=[38.0, 762.0, 1590.0, 3450.0], rates=[0.84, 1.03, 1.18, 0.84]), MinimumScheduledParameterSnapshotAdjuster(minimum=14.0)],
        trace=[],
        floor=1.3,
        ceiling=4385.6,
    )


@dataclass
class ScheduledParameterSnapshotView:
    """How screens and exports show a scheduled parameter snapshot."""

    code_text: str
    name: str
    segment_text: str
    updated_at: str
    row_count_text: str
    status_label: str


def to_scheduled_parameter_snapshot_view(item: ScheduledParameterSnapshot) -> ScheduledParameterSnapshotView:
    return ScheduledParameterSnapshotView(
        code_text=truncate(item.code, 120),
        name=item.name,
        segment_text=item.segment,
        updated_at=str(item.updated_at),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_parameter_snapshot_views(
    items: list[ScheduledParameterSnapshot],
) -> list[ScheduledParameterSnapshotView]:
    views: list[ScheduledParameterSnapshotView] = []
    for item in items:
        views.append(to_scheduled_parameter_snapshot_view(item))
    return views


def sum_scheduled_parameter_snapshot_view(view: ScheduledParameterSnapshotView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_updated_at) + float(parsed_row_count)


@dataclass
class ScheduledParameterSnapshotReport:
    """Totals of scheduled parameter snapshots by segment."""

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


def build_scheduled_parameter_snapshot_report(
    title: str,
    items: list[ScheduledParameterSnapshot],
    clock: Clock,
) -> ScheduledParameterSnapshotReport:
    groups: dict[str, list[ScheduledParameterSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledParameterSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ScheduledParameterSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_parameter_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10291.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10291.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_scheduled_parameter_snapshot_code(code: str) -> str:
    """Puts a scheduled parameter snapshot code in its canonical SPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPS-"):
        return clean
    return f"SPS-{clean.replace(' ', '-')}"
