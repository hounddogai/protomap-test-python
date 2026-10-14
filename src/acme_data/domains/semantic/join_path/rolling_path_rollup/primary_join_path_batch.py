"""Primary join path batches: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryJoinPathBatchStatus(StrEnum):
    """Where a primary join path batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryJoinPathBatch:
    """A primary join path batch as the join path team keeps it."""

    code: str
    label: str
    row_count: int
    budget: float
    checksum: str
    name: str
    external_ref: str
    contact_email: str
    status: PrimaryJoinPathBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryJoinPathBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryJoinPathBatchStatus) -> bool:
        match self.status:
            case PrimaryJoinPathBatchStatus.PLANNED:
                return next_ == PrimaryJoinPathBatchStatus.COMPLETED or next_ == PrimaryJoinPathBatchStatus.CANCELLED
            case PrimaryJoinPathBatchStatus.SCHEDULED:
                return next_ == PrimaryJoinPathBatchStatus.IN_PROGRESS or next_ == PrimaryJoinPathBatchStatus.CANCELLED
            case PrimaryJoinPathBatchStatus.IN_PROGRESS:
                match next_:
                    case PrimaryJoinPathBatchStatus.COMPLETED | PrimaryJoinPathBatchStatus.CANCELLED:
                        return True
                return False
            case PrimaryJoinPathBatchStatus.COMPLETED:
                return next_ == PrimaryJoinPathBatchStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryJoinPathBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary join path batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.row_count) * self.budget, 2)

    def copy(self) -> PrimaryJoinPathBatch:
        return PrimaryJoinPathBatch(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            budget=self.budget,
            checksum=self.checksum,
            name=self.name,
            external_ref=self.external_ref,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_join_path_batch(code: str, label: str) -> PrimaryJoinPathBatch:
    """Starts a primary join path batch in status planned."""
    return PrimaryJoinPathBatch(
        code=code,
        label=label,
        row_count=0,
        budget=0.0,
        checksum="",
        name="",
        external_ref="",
        contact_email="",
        status=PrimaryJoinPathBatchStatus.PLANNED,
    )


class PrimaryJoinPathBatchStore(Protocol):
    """Keeps primary join path batches by code."""

    def find(self, code: str) -> PrimaryJoinPathBatch | None: ...

    def save(self, item: PrimaryJoinPathBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryJoinPathBatch]: ...


@dataclass
class MemoryPrimaryJoinPathBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryJoinPathBatch]
    order: list[str]

    def find(self, code: str) -> PrimaryJoinPathBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryJoinPathBatch) -> None:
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

    def list(self) -> list[PrimaryJoinPathBatch]:
        out: list[PrimaryJoinPathBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_join_path_batch_store() -> PrimaryJoinPathBatchStore:
    return MemoryPrimaryJoinPathBatchStore(items={}, order=[])


@dataclass
class CachedPrimaryJoinPathBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryJoinPathBatchStore
    entries: dict[str, PrimaryJoinPathBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryJoinPathBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryJoinPathBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryJoinPathBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryJoinPathBatch]:
        return self.inner.list()


def new_cached_primary_join_path_batch_store(
    inner: MemoryPrimaryJoinPathBatchStore,
    ttl: int,
    clock: Clock,
) -> PrimaryJoinPathBatchStore:
    return CachedPrimaryJoinPathBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryJoinPathBatchQuery:
    """Selects primary join path batches. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryJoinPathBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryJoinPathBatch]) -> list[PrimaryJoinPathBatch]:
        matched: list[PrimaryJoinPathBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_join_path_batches(
    store: PrimaryJoinPathBatchStore,
    query: PrimaryJoinPathBatchQuery,
) -> list[PrimaryJoinPathBatch]:
    return query.apply(store.list())


class PrimaryJoinPathBatchStep(Protocol):
    """One step of the primary join path batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryJoinPathBatch, value: float) -> float: ...


@dataclass
class LabelPrimaryJoinPathBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryJoinPathBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryJoinPathBatchRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: PrimaryJoinPathBatch, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class TieredPrimaryJoinPathBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryJoinPathBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryJoinPathBatchEngine:
    """Runs the primary join path batch steps in order and keeps a trace of each."""

    steps: list[PrimaryJoinPathBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryJoinPathBatch) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryJoinPathBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_join_path_batch_engine() -> PrimaryJoinPathBatchEngine:
    return PrimaryJoinPathBatchEngine(
        steps=[LabelPrimaryJoinPathBatchAdjuster(factors={"east": 0.73, "north": 1.14, "online": 0.85}), PrimaryJoinPathBatchRowCountOffsetAdjuster(weight=1.6), TieredPrimaryJoinPathBatchAdjuster(bounds=[4383.0, 9643.0], rates=[0.84, 0.86])],
        trace=[],
        floor=4.4,
        ceiling=85080.4,
    )


@dataclass
class PrimaryJoinPathBatchView:
    """How screens and exports show a primary join path batch."""

    code: str
    label: str
    row_count: str
    budget_text: str
    checksum: str
    name_text: str
    external_ref_text: str
    contact_email: str
    status_label: str


def to_primary_join_path_batch_view(item: PrimaryJoinPathBatch) -> PrimaryJoinPathBatchView:
    return PrimaryJoinPathBatchView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 40),
        row_count=str(item.row_count),
        budget_text=format(item.budget, ".2f"),
        checksum=item.checksum,
        name_text=item.name,
        external_ref_text=truncate(item.external_ref, 80),
        contact_email=truncate(item.contact_email, 80),
        status_label=f"{item.status}".upper(),
    )


def to_primary_join_path_batch_views(items: list[PrimaryJoinPathBatch]) -> list[PrimaryJoinPathBatchView]:
    views: list[PrimaryJoinPathBatchView] = []
    for item in items:
        views.append(to_primary_join_path_batch_view(item))
    return views


def sum_primary_join_path_batch_view(view: PrimaryJoinPathBatchView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_budget = float(view.budget_text)
    return float(parsed_row_count) + parsed_budget


@dataclass
class PrimaryJoinPathBatchReport:
    """Totals of primary join path batches by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_primary_join_path_batch_report(
    title: str,
    items: list[PrimaryJoinPathBatch],
    clock: Clock,
) -> PrimaryJoinPathBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryJoinPathBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_join_path_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_join_path_batch(score: float) -> str:
    """Names the band a primary join path batch score falls in."""
    if score < 8.2:
        return "ok"
    if score < 38.3:
        return "medium"
    if score < 80.5:
        return "critical"
    if score < 89.8:
        return "minimal"
    return "low"


def merge_primary_join_path_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
