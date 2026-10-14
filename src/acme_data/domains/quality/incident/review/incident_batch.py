"""Incident batches: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentBatchStatus(StrEnum):
    """Where a incident batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IncidentBatch:
    """A incident batch as the incident team keeps it."""

    code: str
    title: str
    description: str
    retries: int
    approved: bool
    schema_version: int
    watermark: int
    dataset_id: str
    archived: bool
    status: IncidentBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IncidentBatchStatus) -> bool:
        match self.status:
            case IncidentBatchStatus.PLANNED:
                return next_ == IncidentBatchStatus.SCHEDULED or next_ == IncidentBatchStatus.COMPLETED
            case IncidentBatchStatus.SCHEDULED:
                match next_:
                    case IncidentBatchStatus.IN_PROGRESS | IncidentBatchStatus.COMPLETED:
                        return True
                return False
            case IncidentBatchStatus.IN_PROGRESS:
                match next_:
                    case IncidentBatchStatus.COMPLETED | IncidentBatchStatus.CANCELLED:
                        return True
                return False
            case IncidentBatchStatus.COMPLETED:
                return next_ == IncidentBatchStatus.CANCELLED
        return False

    def move_to(self, next_: IncidentBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(float(self.watermark) - float(self.retries), 2)

    def copy(self) -> IncidentBatch:
        return IncidentBatch(
            code=self.code,
            title=self.title,
            description=self.description,
            retries=self.retries,
            approved=self.approved,
            schema_version=self.schema_version,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_incident_batch(code: str, title: str) -> IncidentBatch:
    """Starts a incident batch in status planned."""
    return IncidentBatch(
        code=code,
        title=title,
        description="",
        retries=0,
        approved=False,
        schema_version=0,
        watermark=0,
        dataset_id="",
        archived=False,
        status=IncidentBatchStatus.PLANNED,
    )


class IncidentBatchStore(Protocol):
    """Keeps incident batches by code."""

    def find(self, code: str) -> IncidentBatch | None: ...

    def save(self, item: IncidentBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentBatch]: ...


@dataclass
class MemoryIncidentBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentBatch]
    order: list[str]

    def find(self, code: str) -> IncidentBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentBatch) -> None:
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

    def list(self) -> list[IncidentBatch]:
        out: list[IncidentBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_batch_store() -> IncidentBatchStore:
    return MemoryIncidentBatchStore(items={}, order=[])


@dataclass
class CachedIncidentBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentBatchStore
    entries: dict[str, IncidentBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentBatch]:
        return self.inner.list()


def new_cached_incident_batch_store(inner: MemoryIncidentBatchStore, ttl: int, clock: Clock) -> IncidentBatchStore:
    return CachedIncidentBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentBatchQuery:
    """Selects incident batches. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentBatch]) -> list[IncidentBatch]:
        matched: list[IncidentBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_batches(store: IncidentBatchStore, query: IncidentBatchQuery) -> list[IncidentBatch]:
    return query.apply(store.list())


class IncidentBatchStep(Protocol):
    """One step of the incident batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentBatch, value: float) -> float: ...


@dataclass
class CapIncidentBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredIncidentBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedIncidentBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentBatchEngine:
    """Runs the incident batch steps in order and keeps a trace of each."""

    steps: list[IncidentBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IncidentBatch) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_incident_batch_engine(flags: Registry) -> IncidentBatchEngine:
    return IncidentBatchEngine(
        steps=[CapIncidentBatchAdjuster(cap=17374.0), TieredIncidentBatchAdjuster(bounds=[1724.0, 2103.0, 7420.0, 9616.0], rates=[1.14, 1.14, 0.95, 0.98]), FlaggedIncidentBatchAdjuster(flags=flags, flag="incident-batch-primary", percent=2.6)],
        trace=[],
        floor=2.3,
        ceiling=57187.1,
    )


@dataclass
class IncidentBatchView:
    """How screens and exports show a incident batch."""

    code: str
    title: str
    description: str
    retries: str
    approved: str
    schema_version: str
    watermark_text: str
    dataset_id: str
    archived: str
    status_label: str


def to_incident_batch_view(item: IncidentBatch) -> IncidentBatchView:
    return IncidentBatchView(
        code=item.code,
        title=item.title,
        description=item.description,
        retries=str(item.retries),
        approved=f"{item.approved}",
        schema_version=str(item.schema_version),
        watermark_text=str(item.watermark),
        dataset_id=item.dataset_id,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_incident_batch_views(items: list[IncidentBatch]) -> list[IncidentBatchView]:
    views: list[IncidentBatchView] = []
    for item in items:
        views.append(to_incident_batch_view(item))
    return views


def sum_incident_batch_view(view: IncidentBatchView) -> float:
    parsed_retries = int(view.retries)
    parsed_schema_version = int(view.schema_version)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_retries) + float(parsed_schema_version) + float(parsed_watermark)


@dataclass
class IncidentBatchReport:
    """Totals of incident batches by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_incident_batch_report(title: str, items: list[IncidentBatch], clock: Clock) -> IncidentBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return IncidentBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_batch_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_incident_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def incident_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90802.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90802.0:
            break
        spent += amount
        accepted += 1
    return accepted


def incident_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
