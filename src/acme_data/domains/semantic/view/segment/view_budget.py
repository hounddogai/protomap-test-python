"""View budgets: the record, its stores, calculation, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.budget.measure_plan import MeasurePlan
from acme_data.domains.semantic.measure.budget.measure_tier import normalize_measure_tier_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewBudgetStatus(StrEnum):
    """Where a view budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ViewBudget:
    """The record of a view budget and its current status."""

    code: str
    label: str
    null_ratio: float
    ends_at: int
    created_at: int
    version: int
    country: str
    status: ViewBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ViewBudgetStatus) -> bool:
        match self.status:
            case ViewBudgetStatus.REQUESTED:
                match next_:
                    case ViewBudgetStatus.REVOKED | ViewBudgetStatus.EXPIRED:
                        return True
                return False
            case ViewBudgetStatus.GRANTED:
                match next_:
                    case ViewBudgetStatus.REVOKED | ViewBudgetStatus.EXPIRED:
                        return True
                return False
            case ViewBudgetStatus.REVOKED:
                match next_:
                    case ViewBudgetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_load(self) -> float:
        return round(float(self.version) - float(self.created_at), 2)

    def copy(self) -> ViewBudget:
        return ViewBudget(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            ends_at=self.ends_at,
            created_at=self.created_at,
            version=self.version,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_view_budget(code: str, label: str) -> ViewBudget:
    """Starts a view budget in status requested."""
    return ViewBudget(
        code=code,
        label=label,
        null_ratio=0.0,
        ends_at=0,
        created_at=0,
        version=0,
        country="",
        status=ViewBudgetStatus.REQUESTED,
    )


class ViewBudgetStore(Protocol):
    """Keeps view budgets by code."""

    def find(self, code: str) -> ViewBudget | None: ...

    def save(self, item: ViewBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewBudget]: ...


@dataclass
class MemoryViewBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewBudget]
    order: list[str]

    def find(self, code: str) -> ViewBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewBudget) -> None:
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

    def list(self) -> list[ViewBudget]:
        out: list[ViewBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_budget_store() -> ViewBudgetStore:
    return MemoryViewBudgetStore(items={}, order=[])


@dataclass
class CachedViewBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewBudgetStore
    entries: dict[str, ViewBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewBudget]:
        return self.inner.list()


def new_cached_view_budget_store(inner: MemoryViewBudgetStore, ttl: int, clock: Clock) -> ViewBudgetStore:
    return CachedViewBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewBudgetQuery:
    """Selects view budgets. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewBudget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewBudget]) -> list[ViewBudget]:
        matched: list[ViewBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_budgets(store: ViewBudgetStore, query: ViewBudgetQuery) -> list[ViewBudget]:
    return query.apply(store.list())


class ViewBudgetFactor(Protocol):
    """One step of the view budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewBudget, value: float) -> float: ...


@dataclass
class CapViewBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingViewBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredViewBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ViewBudgetCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ViewBudget, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class ViewBudgetEngine:
    """Runs the view budget steps in order and keeps a trace of each."""

    steps: list[ViewBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ViewBudget) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_view_budget_engine() -> ViewBudgetEngine:
    return ViewBudgetEngine(
        steps=[CapViewBudgetAdjuster(cap=5024.0), RoundingViewBudgetAdjuster(step=0.1), TieredViewBudgetAdjuster(bounds=[1493.0, 5502.0, 5725.0, 9006.0], rates=[0.87, 0.87, 1.19, 1.17]), ViewBudgetCreatedAtOffsetAdjuster(weight=1.7)],
        trace=[],
        floor=0.6,
        ceiling=52680.3,
    )


@dataclass
class ViewBudgetView:
    """How screens and exports show a view budget."""

    code: str
    label: str
    null_ratio: str
    ends_at: str
    created_at_text: str
    version: str
    country: str
    status_label: str


def to_view_budget_view(item: ViewBudget) -> ViewBudgetView:
    return ViewBudgetView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        ends_at=str(item.ends_at),
        created_at_text=str(item.created_at),
        version=str(item.version),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_view_budget_views(items: list[ViewBudget]) -> list[ViewBudgetView]:
    views: list[ViewBudgetView] = []
    for item in items:
        views.append(to_view_budget_view(item))
    return views


def sum_view_budget_view(view: ViewBudgetView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_ends_at = int(view.ends_at)
    parsed_created_at = int(view.created_at_text)
    return parsed_null_ratio + float(parsed_ends_at) + float(parsed_created_at)


@dataclass
class ViewBudgetReport:
    """Totals of view budgets by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_view_budget_report(title: str, items: list[ViewBudget], clock: Clock) -> ViewBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ViewBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_view_budget(score: float) -> str:
    """Names the band a view budget score falls in."""
    if score < 37.3:
        return "medium"
    if score < 45.5:
        return "minimal"
    return "watch"


def view_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26621.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26621.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_measure_plans_for_budget(items: list[MeasurePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_view_budgets_from_plan(items: list[MeasurePlan]) -> list[ViewBudget]:
    out: list[ViewBudget] = []
    for item in items:
        derived = new_view_budget(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_view_budget(item: ViewBudget) -> str:
    return normalize_measure_tier_code(item.code)
