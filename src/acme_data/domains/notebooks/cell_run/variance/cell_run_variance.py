"""Cell run variances: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.draft.parameter_draft import ParameterDraft, classify_parameter_draft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunVarianceStatus(StrEnum):
    """Where a cell run variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CellRunVariance:
    """A cell run variance as the cell run team keeps it."""

    code: str
    label: str
    updated_at: int
    notes: str
    ends_at: int
    status: CellRunVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CellRunVarianceStatus) -> bool:
        match self.status:
            case CellRunVarianceStatus.NEW:
                return next_ == CellRunVarianceStatus.QUEUED or next_ == CellRunVarianceStatus.FAILED
            case CellRunVarianceStatus.QUEUED:
                match next_:
                    case CellRunVarianceStatus.RUNNING | CellRunVarianceStatus.DONE:
                        return True
                return False
            case CellRunVarianceStatus.RUNNING:
                match next_:
                    case CellRunVarianceStatus.DONE | CellRunVarianceStatus.FAILED:
                        return True
                return False
            case CellRunVarianceStatus.DONE:
                match next_:
                    case CellRunVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(float(self.ends_at) - float(self.updated_at), 2)

    def copy(self) -> CellRunVariance:
        return CellRunVariance(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            notes=self.notes,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cell_run_variance(code: str, label: str) -> CellRunVariance:
    """Starts a cell run variance in status new."""
    return CellRunVariance(
        code=code,
        label=label,
        updated_at=0,
        notes="",
        ends_at=0,
        status=CellRunVarianceStatus.NEW,
    )


class CellRunVarianceStore(Protocol):
    """Keeps cell run variances by code."""

    def find(self, code: str) -> CellRunVariance | None: ...

    def save(self, item: CellRunVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunVariance]: ...


@dataclass
class MemoryCellRunVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunVariance]
    order: list[str]

    def find(self, code: str) -> CellRunVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunVariance) -> None:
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

    def list(self) -> list[CellRunVariance]:
        out: list[CellRunVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_variance_store() -> CellRunVarianceStore:
    return MemoryCellRunVarianceStore(items={}, order=[])


@dataclass
class CachedCellRunVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunVarianceStore
    entries: dict[str, CellRunVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunVariance]:
        return self.inner.list()


def new_cached_cell_run_variance_store(
    inner: MemoryCellRunVarianceStore,
    ttl: int,
    clock: Clock,
) -> CellRunVarianceStore:
    return CachedCellRunVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunVarianceQuery:
    """Selects cell run variances. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunVariance]) -> list[CellRunVariance]:
        matched: list[CellRunVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_variances(store: CellRunVarianceStore, query: CellRunVarianceQuery) -> list[CellRunVariance]:
    return query.apply(store.list())


class CellRunVarianceFactor(Protocol):
    """One step of the cell run variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunVariance, value: float) -> float: ...


@dataclass
class LabelCellRunVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CellRunVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCellRunVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CellRunVarianceUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: CellRunVariance, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredCellRunVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CellRunVarianceEngine:
    """Runs the cell run variance steps in order and keeps a trace of each."""

    steps: list[CellRunVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CellRunVariance) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cell_run_variance_engine() -> CellRunVarianceEngine:
    return CellRunVarianceEngine(
        steps=[LabelCellRunVarianceAdjuster(factors={"online": 1.18}), MinimumCellRunVarianceAdjuster(minimum=36.7), CellRunVarianceUpdatedAtOffsetAdjuster(weight=1.28), TieredCellRunVarianceAdjuster(bounds=[1224.0, 4334.0, 8324.0, 9508.0], rates=[0.95, 1.01, 1.03, 1.01])],
        trace=[],
        floor=3.7,
        ceiling=68085.7,
    )


@dataclass
class CellRunVarianceReport:
    """Totals of cell run variances by label."""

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


def build_cell_run_variance_report(title: str, items: list[CellRunVariance], clock: Clock) -> CellRunVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return CellRunVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18302.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18302.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_cell_run_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_parameter_drafts_for_variance(items: list[ParameterDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_cell_run_variances_from_draft(items: list[ParameterDraft]) -> list[CellRunVariance]:
    out: list[CellRunVariance] = []
    for item in items:
        derived = new_cell_run_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_cell_run_variance(item: CellRunVariance) -> str:
    return classify_parameter_draft(item.projected_total())
