"""Adaptive warehouse credit rollups: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveWarehouseCreditRollupStatus(StrEnum):
    """Where a adaptive warehouse credit rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveWarehouseCreditRollup:
    """One adaptive warehouse credit rollup, with what the planners need to act on it."""

    code: str
    name: str
    cost: float
    attributes: dict[str, str]
    reviewer: str
    priority: int
    unit: str
    phone: str
    column: str
    country: str
    status: AdaptiveWarehouseCreditRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveWarehouseCreditRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveWarehouseCreditRollupStatus) -> bool:
        match self.status:
            case AdaptiveWarehouseCreditRollupStatus.OPEN:
                match next_:
                    case AdaptiveWarehouseCreditRollupStatus.IN_REVIEW:
                        return True
                return False
            case AdaptiveWarehouseCreditRollupStatus.IN_REVIEW:
                return next_ == AdaptiveWarehouseCreditRollupStatus.RESOLVED
            case AdaptiveWarehouseCreditRollupStatus.RESOLVED:
                match next_:
                    case AdaptiveWarehouseCreditRollupStatus.REOPENED | AdaptiveWarehouseCreditRollupStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveWarehouseCreditRollupStatus.REOPENED:
                match next_:
                    case AdaptiveWarehouseCreditRollupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveWarehouseCreditRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive warehouse credit rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.priority) * self.cost, 2)

    def copy(self) -> AdaptiveWarehouseCreditRollup:
        return AdaptiveWarehouseCreditRollup(
            code=self.code,
            name=self.name,
            cost=self.cost,
            attributes=self.attributes,
            reviewer=self.reviewer,
            priority=self.priority,
            unit=self.unit,
            phone=self.phone,
            column=self.column,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_warehouse_credit_rollup(code: str, name: str) -> AdaptiveWarehouseCreditRollup:
    """Starts a adaptive warehouse credit rollup in status open."""
    return AdaptiveWarehouseCreditRollup(
        code=code,
        name=name,
        cost=0.0,
        attributes={},
        reviewer="",
        priority=0,
        unit="",
        phone="",
        column="",
        country="",
        status=AdaptiveWarehouseCreditRollupStatus.OPEN,
    )


class AdaptiveWarehouseCreditRollupStore(Protocol):
    """Keeps adaptive warehouse credit rollups by code."""

    def find(self, code: str) -> AdaptiveWarehouseCreditRollup | None: ...

    def save(self, item: AdaptiveWarehouseCreditRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveWarehouseCreditRollup]: ...


@dataclass
class MemoryAdaptiveWarehouseCreditRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveWarehouseCreditRollup]
    order: list[str]

    def find(self, code: str) -> AdaptiveWarehouseCreditRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveWarehouseCreditRollup) -> None:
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

    def list(self) -> list[AdaptiveWarehouseCreditRollup]:
        out: list[AdaptiveWarehouseCreditRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_warehouse_credit_rollup_store() -> AdaptiveWarehouseCreditRollupStore:
    return MemoryAdaptiveWarehouseCreditRollupStore(items={}, order=[])


@dataclass
class CachedAdaptiveWarehouseCreditRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveWarehouseCreditRollupStore
    entries: dict[str, AdaptiveWarehouseCreditRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveWarehouseCreditRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveWarehouseCreditRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveWarehouseCreditRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveWarehouseCreditRollup]:
        return self.inner.list()


def new_cached_adaptive_warehouse_credit_rollup_store(
    inner: MemoryAdaptiveWarehouseCreditRollupStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveWarehouseCreditRollupStore:
    return CachedAdaptiveWarehouseCreditRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveWarehouseCreditRollupQuery:
    """Selects adaptive warehouse credit rollups. Empty fields match all."""

    unit: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveWarehouseCreditRollup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveWarehouseCreditRollup]) -> list[AdaptiveWarehouseCreditRollup]:
        matched: list[AdaptiveWarehouseCreditRollup] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_warehouse_credit_rollups(
    store: AdaptiveWarehouseCreditRollupStore,
    query: AdaptiveWarehouseCreditRollupQuery,
) -> list[AdaptiveWarehouseCreditRollup]:
    return query.apply(store.list())


class AdaptiveWarehouseCreditRollupStep(Protocol):
    """One step of the adaptive warehouse credit rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveWarehouseCreditRollup, value: float) -> float: ...


@dataclass
class PercentAdaptiveWarehouseCreditRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveWarehouseCreditRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveWarehouseCreditRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveWarehouseCreditRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingAdaptiveWarehouseCreditRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveWarehouseCreditRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAdaptiveWarehouseCreditRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveWarehouseCreditRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveWarehouseCreditRollupEngine:
    """Runs the adaptive warehouse credit rollup steps in order and keeps a trace of each."""

    steps: list[AdaptiveWarehouseCreditRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveWarehouseCreditRollup) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveWarehouseCreditRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_warehouse_credit_rollup_engine() -> AdaptiveWarehouseCreditRollupEngine:
    return AdaptiveWarehouseCreditRollupEngine(
        steps=[PercentAdaptiveWarehouseCreditRollupAdjuster(percent=-9.6), CapAdaptiveWarehouseCreditRollupAdjuster(cap=28509.0), RoundingAdaptiveWarehouseCreditRollupAdjuster(step=0.5), MinimumAdaptiveWarehouseCreditRollupAdjuster(minimum=9.1)],
        trace=[],
        floor=0.6,
        ceiling=88305.4,
    )


@dataclass
class AdaptiveWarehouseCreditRollupView:
    """How screens and exports show a adaptive warehouse credit rollup."""

    code: str
    name_text: str
    cost: str
    reviewer_text: str
    priority: str
    unit: str
    phone: str
    column: str
    country: str
    status_label: str


def to_adaptive_warehouse_credit_rollup_view(
    item: AdaptiveWarehouseCreditRollup,
) -> AdaptiveWarehouseCreditRollupView:
    return AdaptiveWarehouseCreditRollupView(
        code=item.code,
        name_text=item.name,
        cost=format(item.cost, ".2f"),
        reviewer_text=item.reviewer,
        priority=str(item.priority),
        unit=truncate(item.unit, 80),
        phone=item.phone,
        column=item.column,
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_warehouse_credit_rollup_views(
    items: list[AdaptiveWarehouseCreditRollup],
) -> list[AdaptiveWarehouseCreditRollupView]:
    views: list[AdaptiveWarehouseCreditRollupView] = []
    for item in items:
        views.append(to_adaptive_warehouse_credit_rollup_view(item))
    return views


def sum_adaptive_warehouse_credit_rollup_view(view: AdaptiveWarehouseCreditRollupView) -> float:
    parsed_cost = float(view.cost)
    parsed_priority = int(view.priority)
    return parsed_cost + float(parsed_priority)


@dataclass
class AdaptiveWarehouseCreditRollupReport:
    """Totals of adaptive warehouse credit rollups by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_adaptive_warehouse_credit_rollup_report(
    title: str,
    items: list[AdaptiveWarehouseCreditRollup],
    clock: Clock,
) -> AdaptiveWarehouseCreditRollupReport:
    groups: dict[str, list[AdaptiveWarehouseCreditRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveWarehouseCreditRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return AdaptiveWarehouseCreditRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_warehouse_credit_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_warehouse_credit_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_warehouse_credit_rollup(score: float) -> str:
    """Names the band a adaptive warehouse credit rollup score falls in."""
    if score < 5.0:
        return "medium"
    if score < 75.0:
        return "critical"
    if score < 91.8:
        return "low"
    return "watch"
