"""Query plan windows: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class QueryPlanWindowStatus(StrEnum):
    """Where a query plan window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QueryPlanWindow:
    """A query plan window. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    budget: float
    archived: bool
    batch_size: int
    grace_days: int
    floor_value: float
    timezone: str
    ceiling: float
    status: QueryPlanWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QueryPlanWindowStatus) -> bool:
        match self.status:
            case QueryPlanWindowStatus.PROPOSED:
                match next_:
                    case QueryPlanWindowStatus.WITHDRAWN:
                        return True
                return False
            case QueryPlanWindowStatus.APPROVED:
                return next_ == QueryPlanWindowStatus.WITHDRAWN
            case QueryPlanWindowStatus.REJECTED:
                return next_ == QueryPlanWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: QueryPlanWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query plan window'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.grace_days) - float(self.batch_size), 2)

    def copy(self) -> QueryPlanWindow:
        return QueryPlanWindow(
            code=self.code,
            title=self.title,
            column=self.column,
            budget=self.budget,
            archived=self.archived,
            batch_size=self.batch_size,
            grace_days=self.grace_days,
            floor_value=self.floor_value,
            timezone=self.timezone,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_plan_window(code: str, title: str) -> QueryPlanWindow:
    """Starts a query plan window in status proposed."""
    return QueryPlanWindow(
        code=code,
        title=title,
        column="",
        budget=0.0,
        archived=False,
        batch_size=0,
        grace_days=0,
        floor_value=0.0,
        timezone="",
        ceiling=0.0,
        status=QueryPlanWindowStatus.PROPOSED,
    )


class QueryPlanWindowStore(Protocol):
    """Keeps query plan windows by code."""

    def find(self, code: str) -> QueryPlanWindow | None: ...

    def save(self, item: QueryPlanWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanWindow]: ...


@dataclass
class MemoryQueryPlanWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanWindow]
    order: list[str]

    def find(self, code: str) -> QueryPlanWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanWindow) -> None:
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

    def list(self) -> list[QueryPlanWindow]:
        out: list[QueryPlanWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_window_store() -> QueryPlanWindowStore:
    return MemoryQueryPlanWindowStore(items={}, order=[])


@dataclass
class CachedQueryPlanWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanWindowStore
    entries: dict[str, QueryPlanWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanWindow]:
        return self.inner.list()


def new_cached_query_plan_window_store(
    inner: MemoryQueryPlanWindowStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanWindowStore:
    return CachedQueryPlanWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanWindowQuery:
    """Selects query plan windows. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanWindow]) -> list[QueryPlanWindow]:
        matched: list[QueryPlanWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_windows(store: QueryPlanWindowStore, query: QueryPlanWindowQuery) -> list[QueryPlanWindow]:
    return query.apply(store.list())


class QueryPlanWindowAdjuster(Protocol):
    """One step of the query plan window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanWindow, value: float) -> float: ...


@dataclass
class TitleQueryPlanWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryPlanWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredQueryPlanWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingQueryPlanWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanWindowEngine:
    """Runs the query plan window steps in order and keeps a trace of each."""

    steps: list[QueryPlanWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanWindow) -> float:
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

    def evaluate_all(self, items: list[QueryPlanWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_window_engine() -> QueryPlanWindowEngine:
    return QueryPlanWindowEngine(
        steps=[TitleQueryPlanWindowAdjuster(factors={"online": 1.39, "south": 1.09}), TieredQueryPlanWindowAdjuster(bounds=[2380.0, 6562.0, 6649.0], rates=[1.1, 1.1, 1.15]), RoundingQueryPlanWindowAdjuster(step=5.0)],
        trace=[],
        floor=2.5,
        ceiling=96405.3,
    )


@dataclass
class QueryPlanWindowView:
    """How screens and exports show a query plan window."""

    code: str
    title: str
    column: str
    budget: str
    archived_text: str
    batch_size: str
    grace_days: str
    floor_value_text: str
    timezone: str
    ceiling_text: str
    status_label: str


def to_query_plan_window_view(item: QueryPlanWindow) -> QueryPlanWindowView:
    return QueryPlanWindowView(
        code=item.code,
        title=item.title,
        column=truncate(item.column, 80),
        budget=format(item.budget, ".2f"),
        archived_text=f"{item.archived}",
        batch_size=str(item.batch_size),
        grace_days=str(item.grace_days),
        floor_value_text=format(item.floor_value, ".2f"),
        timezone=item.timezone,
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_window_views(items: list[QueryPlanWindow]) -> list[QueryPlanWindowView]:
    views: list[QueryPlanWindowView] = []
    for item in items:
        views.append(to_query_plan_window_view(item))
    return views


def sum_query_plan_window_view(view: QueryPlanWindowView) -> float:
    parsed_budget = float(view.budget)
    parsed_batch_size = int(view.batch_size)
    parsed_grace_days = int(view.grace_days)
    return parsed_budget + float(parsed_batch_size) + float(parsed_grace_days)


def merge_query_plan_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_plan_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_query_plan_window_code(code: str) -> str:
    """Puts a query plan window code in its canonical QPW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPW-"):
        return clean
    return f"QPW-{clean.replace(' ', '-')}"


def query_plan_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
