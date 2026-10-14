"""Regional cell run adjustments: the record, its stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.schedule.weighted_cell_run_exception import (
    WeightedCellRunException,
    classify_weighted_cell_run_exception,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class RegionalCellRunAdjustmentStatus(StrEnum):
    """Where a regional cell run adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalCellRunAdjustment:
    """A regional cell run adjustment as the cell run team keeps it."""

    code: str
    title: str
    segment: str
    unit: str
    locale: str
    budget: float
    region: str
    window_days: int
    tags: list[str]
    version: int
    status: RegionalCellRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCellRunAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalCellRunAdjustmentStatus) -> bool:
        match self.status:
            case RegionalCellRunAdjustmentStatus.NEW:
                return next_ == RegionalCellRunAdjustmentStatus.FAILED
            case RegionalCellRunAdjustmentStatus.QUEUED:
                match next_:
                    case RegionalCellRunAdjustmentStatus.DONE | RegionalCellRunAdjustmentStatus.FAILED:
                        return True
                return False
            case RegionalCellRunAdjustmentStatus.RUNNING:
                match next_:
                    case RegionalCellRunAdjustmentStatus.DONE | RegionalCellRunAdjustmentStatus.FAILED:
                        return True
                return False
            case RegionalCellRunAdjustmentStatus.DONE:
                return next_ == RegionalCellRunAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: RegionalCellRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cell run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.version) - float(self.window_days), 2)

    def copy(self) -> RegionalCellRunAdjustment:
        return RegionalCellRunAdjustment(
            code=self.code,
            title=self.title,
            segment=self.segment,
            unit=self.unit,
            locale=self.locale,
            budget=self.budget,
            region=self.region,
            window_days=self.window_days,
            tags=self.tags,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_cell_run_adjustment(code: str, title: str) -> RegionalCellRunAdjustment:
    """Starts a regional cell run adjustment in status new."""
    return RegionalCellRunAdjustment(
        code=code,
        title=title,
        segment="",
        unit="",
        locale="",
        budget=0.0,
        region="",
        window_days=0,
        tags=[],
        version=0,
        status=RegionalCellRunAdjustmentStatus.NEW,
    )


class RegionalCellRunAdjustmentStore(Protocol):
    """Keeps regional cell run adjustments by code."""

    def find(self, code: str) -> RegionalCellRunAdjustment | None: ...

    def save(self, item: RegionalCellRunAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCellRunAdjustment]: ...


@dataclass
class MemoryRegionalCellRunAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCellRunAdjustment]
    order: list[str]

    def find(self, code: str) -> RegionalCellRunAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCellRunAdjustment) -> None:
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

    def list(self) -> list[RegionalCellRunAdjustment]:
        out: list[RegionalCellRunAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cell_run_adjustment_store() -> RegionalCellRunAdjustmentStore:
    return MemoryRegionalCellRunAdjustmentStore(items={}, order=[])


@dataclass
class CachedRegionalCellRunAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCellRunAdjustmentStore
    entries: dict[str, RegionalCellRunAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCellRunAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCellRunAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCellRunAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCellRunAdjustment]:
        return self.inner.list()


def new_cached_regional_cell_run_adjustment_store(
    inner: MemoryRegionalCellRunAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalCellRunAdjustmentStore:
    return CachedRegionalCellRunAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCellRunAdjustmentQuery:
    """Selects regional cell run adjustments. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCellRunAdjustment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCellRunAdjustment]) -> list[RegionalCellRunAdjustment]:
        matched: list[RegionalCellRunAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cell_run_adjustments(
    store: RegionalCellRunAdjustmentStore,
    query: RegionalCellRunAdjustmentQuery,
) -> list[RegionalCellRunAdjustment]:
    return query.apply(store.list())


@dataclass
class RegionalCellRunAdjustmentView:
    """How screens and exports show a regional cell run adjustment."""

    code: str
    title: str
    segment_text: str
    unit: str
    locale: str
    budget_text: str
    region: str
    window_days: str
    version: str
    status_label: str


def to_regional_cell_run_adjustment_view(item: RegionalCellRunAdjustment) -> RegionalCellRunAdjustmentView:
    return RegionalCellRunAdjustmentView(
        code=item.code,
        title=item.title,
        segment_text=item.segment,
        unit=truncate(item.unit, 64),
        locale=item.locale,
        budget_text=format(item.budget, ".2f"),
        region=item.region,
        window_days=str(item.window_days),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_regional_cell_run_adjustment_views(
    items: list[RegionalCellRunAdjustment],
) -> list[RegionalCellRunAdjustmentView]:
    views: list[RegionalCellRunAdjustmentView] = []
    for item in items:
        views.append(to_regional_cell_run_adjustment_view(item))
    return views


def sum_regional_cell_run_adjustment_view(view: RegionalCellRunAdjustmentView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_window_days = int(view.window_days)
    parsed_version = int(view.version)
    return parsed_budget + float(parsed_window_days) + float(parsed_version)


def regional_cell_run_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95549.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95549.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_regional_cell_run_adjustment_code(code: str) -> str:
    """Puts a regional cell run adjustment code in its canonical RCRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRA-"):
        return clean
    return f"RCRA-{clean.replace(' ', '-')}"


def classify_regional_cell_run_adjustment(score: float) -> str:
    """Names the band a regional cell run adjustment score falls in."""
    if score < 6.2:
        return "medium"
    if score < 37.4:
        return "low"
    if score < 59.5:
        return "critical"
    if score < 88.9:
        return "ok"
    return "watch"


def summarize_weighted_cell_run_exceptions_for_adjustment(
    items: list[WeightedCellRunException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_regional_cell_run_adjustments_from_exception(
    items: list[WeightedCellRunException],
) -> list[RegionalCellRunAdjustment]:
    out: list[RegionalCellRunAdjustment] = []
    for item in items:
        derived = new_regional_cell_run_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_regional_cell_run_adjustment(item: RegionalCellRunAdjustment) -> str:
    return classify_weighted_cell_run_exception(item.effective_total())
