"""Cell run summaries: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.snapshot.schedule_estimate import classify_schedule_estimate
from acme_data.domains.notebooks.schedule.snapshot.scheduled_schedule_snapshot import ScheduledScheduleSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class CellRunSummaryStatus(StrEnum):
    """Where a cell run summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunSummary:
    """A cell run summary as the cell run team keeps it."""

    code: str
    title: str
    source: str
    reviewer: str
    null_ratio: float
    model_id: str
    attempts: int
    capacity: int
    bytes_scanned: int
    updated_at: int
    status: CellRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunSummaryStatus) -> bool:
        match self.status:
            case CellRunSummaryStatus.OPEN:
                return next_ == CellRunSummaryStatus.IN_REVIEW or next_ == CellRunSummaryStatus.ARCHIVED
            case CellRunSummaryStatus.IN_REVIEW:
                match next_:
                    case CellRunSummaryStatus.REOPENED:
                        return True
                return False
            case CellRunSummaryStatus.RESOLVED:
                match next_:
                    case CellRunSummaryStatus.REOPENED | CellRunSummaryStatus.ARCHIVED:
                        return True
                return False
            case CellRunSummaryStatus.REOPENED:
                match next_:
                    case CellRunSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'cell run summary'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) - float(self.attempts), 2)

    def copy(self) -> CellRunSummary:
        return CellRunSummary(
            code=self.code,
            title=self.title,
            source=self.source,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            model_id=self.model_id,
            attempts=self.attempts,
            capacity=self.capacity,
            bytes_scanned=self.bytes_scanned,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_cell_run_summary(code: str, title: str) -> CellRunSummary:
    """Starts a cell run summary in status open."""
    return CellRunSummary(
        code=code,
        title=title,
        source="",
        reviewer="",
        null_ratio=0.0,
        model_id="",
        attempts=0,
        capacity=0,
        bytes_scanned=0,
        updated_at=0,
        status=CellRunSummaryStatus.OPEN,
    )


class CellRunSummaryStore(Protocol):
    """Keeps cell run summaries by code."""

    def find(self, code: str) -> CellRunSummary | None: ...

    def save(self, item: CellRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunSummary]: ...


@dataclass
class MemoryCellRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunSummary]
    order: list[str]

    def find(self, code: str) -> CellRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunSummary) -> None:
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

    def list(self) -> list[CellRunSummary]:
        out: list[CellRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_summary_store() -> CellRunSummaryStore:
    return MemoryCellRunSummaryStore(items={}, order=[])


@dataclass
class CachedCellRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunSummaryStore
    entries: dict[str, CellRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunSummary]:
        return self.inner.list()


def new_cached_cell_run_summary_store(
    inner: MemoryCellRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> CellRunSummaryStore:
    return CachedCellRunSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunSummaryQuery:
    """Selects cell run summaries. Empty fields match all."""

    source: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunSummary]) -> list[CellRunSummary]:
        matched: list[CellRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_summaries(store: CellRunSummaryStore, query: CellRunSummaryQuery) -> list[CellRunSummary]:
    return query.apply(store.list())


class CellRunSummaryFactor(Protocol):
    """One step of the cell run summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunSummary, value: float) -> float: ...


@dataclass
class TieredCellRunSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceCellRunSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: CellRunSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCellRunSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCellRunSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CellRunSummaryEngine:
    """Runs the cell run summary steps in order and keeps a trace of each."""

    steps: list[CellRunSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunSummary) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[CellRunSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_summary_engine() -> CellRunSummaryEngine:
    return CellRunSummaryEngine(
        steps=[TieredCellRunSummaryAdjuster(bounds=[2984.0, 7030.0, 7940.0], rates=[0.99, 1.17, 0.8]), SourceCellRunSummaryAdjuster(factors={"retail": 1.03, "east": 0.98}), CapCellRunSummaryAdjuster(cap=36415.0), MinimumCellRunSummaryAdjuster(minimum=23.4)],
        trace=[],
        floor=3.0,
        ceiling=45214.6,
    )


def normalize_cell_run_summary_code(code: str) -> str:
    """Puts a cell run summary code in its canonical CRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRS-"):
        return clean
    return f"CRS-{clean.replace(' ', '-')}"


def cell_run_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_scheduled_schedule_snapshots_for_summary(items: list[ScheduledScheduleSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_cell_run_summaries_from_snapshot(items: list[ScheduledScheduleSnapshot]) -> list[CellRunSummary]:
    out: list[CellRunSummary] = []
    for item in items:
        derived = new_cell_run_summary(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_cell_run_summary(item: CellRunSummary) -> str:
    return classify_schedule_estimate(item.adjusted_exposure())
