"""Query plan budgets: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class QueryPlanBudgetStatus(StrEnum):
    """Where a query plan budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QueryPlanBudget:
    """The record of a query plan budget and its current status."""

    code: str
    title: str
    ends_at: int
    drift: float
    minimum: float
    duration_minutes: int
    status: QueryPlanBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanBudgetStatus) -> bool:
        match self.status:
            case QueryPlanBudgetStatus.NEW:
                return next_ == QueryPlanBudgetStatus.RUNNING
            case QueryPlanBudgetStatus.QUEUED:
                return next_ == QueryPlanBudgetStatus.RUNNING or next_ == QueryPlanBudgetStatus.FAILED
            case QueryPlanBudgetStatus.RUNNING:
                return next_ == QueryPlanBudgetStatus.DONE or next_ == QueryPlanBudgetStatus.FAILED
            case QueryPlanBudgetStatus.DONE:
                return next_ == QueryPlanBudgetStatus.FAILED
        return False

    def move_to(self, next_: QueryPlanBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'query plan budget'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.duration_minutes) * self.minimum, 2)

    def copy(self) -> QueryPlanBudget:
        return QueryPlanBudget(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            drift=self.drift,
            minimum=self.minimum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_plan_budget(code: str, title: str) -> QueryPlanBudget:
    """Starts a query plan budget in status new."""
    return QueryPlanBudget(
        code=code,
        title=title,
        ends_at=0,
        drift=0.0,
        minimum=0.0,
        duration_minutes=0,
        status=QueryPlanBudgetStatus.NEW,
    )


class QueryPlanBudgetRule(Protocol):
    """A rule a query plan budget must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanBudget) -> list[str]: ...


@dataclass
class QueryPlanBudgetMinimumRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanBudget) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanBudgetDriftRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanBudget) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanBudgetTitleLengthRule:
    max_length: int

    def check(self, item: QueryPlanBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanBudgetRequiredTitleRule:
    message: str

    def check(self, item: QueryPlanBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanBudgetRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanBudgetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanBudget) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanBudgetValidator:
    """Runs every rule of a query plan budget."""

    rules: list[QueryPlanBudgetRule]

    def validate(self, item: QueryPlanBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_budget_validator() -> QueryPlanBudgetValidator:
    return QueryPlanBudgetValidator(
        rules=[QueryPlanBudgetMinimumRangeRule(min=0.7, max=2136.8), QueryPlanBudgetDriftRangeRule(min=6.0, max=3598.4), QueryPlanBudgetTitleLengthRule(max_length=3600), QueryPlanBudgetRequiredTitleRule(message="query plan budget needs this field"), QueryPlanBudgetRequiredCodeRule(message="query plan budget needs a value"), QueryPlanBudgetEndsAtRangeRule(min=64, max=1000)],
    )


class QueryPlanBudgetStore(Protocol):
    """Keeps query plan budgets by code."""

    def find(self, code: str) -> QueryPlanBudget | None: ...

    def save(self, item: QueryPlanBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanBudget]: ...


@dataclass
class MemoryQueryPlanBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanBudget]
    order: list[str]

    def find(self, code: str) -> QueryPlanBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanBudget) -> None:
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

    def list(self) -> list[QueryPlanBudget]:
        out: list[QueryPlanBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_budget_store() -> QueryPlanBudgetStore:
    return MemoryQueryPlanBudgetStore(items={}, order=[])


@dataclass
class CachedQueryPlanBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanBudgetStore
    entries: dict[str, QueryPlanBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanBudget]:
        return self.inner.list()


def new_cached_query_plan_budget_store(
    inner: MemoryQueryPlanBudgetStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanBudgetStore:
    return CachedQueryPlanBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanBudgetQuery:
    """Selects query plan budgets. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanBudget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanBudget]) -> list[QueryPlanBudget]:
        matched: list[QueryPlanBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_budgets(store: QueryPlanBudgetStore, query: QueryPlanBudgetQuery) -> list[QueryPlanBudget]:
    return query.apply(store.list())


class QueryPlanBudgetAdjuster(Protocol):
    """One step of the query plan budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanBudget, value: float) -> float: ...


@dataclass
class CapQueryPlanBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class QueryPlanBudgetEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: QueryPlanBudget, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class PercentQueryPlanBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QueryPlanBudgetEngine:
    """Runs the query plan budget steps in order and keeps a trace of each."""

    steps: list[QueryPlanBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryPlanBudget) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_plan_budget_engine() -> QueryPlanBudgetEngine:
    return QueryPlanBudgetEngine(
        steps=[CapQueryPlanBudgetAdjuster(cap=41702.0), QueryPlanBudgetEndsAtOffsetAdjuster(weight=0.6), PercentQueryPlanBudgetAdjuster(percent=-7.1)],
        trace=[],
        floor=2.8,
        ceiling=35042.6,
    )


@dataclass
class QueryPlanBudgetView:
    """How screens and exports show a query plan budget."""

    code: str
    title: str
    ends_at: str
    drift: str
    minimum_text: str
    duration_minutes: str
    status_label: str


def to_query_plan_budget_view(item: QueryPlanBudget) -> QueryPlanBudgetView:
    return QueryPlanBudgetView(
        code=item.code,
        title=item.title,
        ends_at=str(item.ends_at),
        drift=format(item.drift, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_budget_views(items: list[QueryPlanBudget]) -> list[QueryPlanBudgetView]:
    views: list[QueryPlanBudgetView] = []
    for item in items:
        views.append(to_query_plan_budget_view(item))
    return views


def sum_query_plan_budget_view(view: QueryPlanBudgetView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_drift = float(view.drift)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_ends_at) + parsed_drift + parsed_minimum


def query_plan_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58652.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58652.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_query_plan_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_plan_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def query_plan_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
