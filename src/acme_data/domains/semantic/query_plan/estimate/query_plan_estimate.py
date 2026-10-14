"""Query plan estimates: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.budget.measure_slot import MeasureSlot
from acme_data.domains.semantic.measure.budget.measure_tier import classify_measure_tier
from acme_data.domains.semantic.view.segment.view_window import ViewWindow, view_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class QueryPlanEstimateStatus(StrEnum):
    """Where a query plan estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryPlanEstimate:
    """One query plan estimate, with what the planners need to act on it."""

    code: str
    title: str
    amount: float
    margin: float
    ratio: float
    freshness_hours: int
    starts_at: int
    status: QueryPlanEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanEstimateStatus) -> bool:
        match self.status:
            case QueryPlanEstimateStatus.DRAFT:
                return next_ == QueryPlanEstimateStatus.ACTIVE or next_ == QueryPlanEstimateStatus.CLOSED
            case QueryPlanEstimateStatus.PENDING:
                return next_ == QueryPlanEstimateStatus.ACTIVE
            case QueryPlanEstimateStatus.ACTIVE:
                return next_ == QueryPlanEstimateStatus.CLOSED
            case QueryPlanEstimateStatus.SUSPENDED:
                return next_ == QueryPlanEstimateStatus.CLOSED
        return False

    def move_to(self, next_: QueryPlanEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'query plan estimate'} {self.code}"

    def net_value(self) -> float:
        return round(self.margin * self.ratio, 2)

    def copy(self) -> QueryPlanEstimate:
        return QueryPlanEstimate(
            code=self.code,
            title=self.title,
            amount=self.amount,
            margin=self.margin,
            ratio=self.ratio,
            freshness_hours=self.freshness_hours,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_query_plan_estimate(code: str, title: str) -> QueryPlanEstimate:
    """Starts a query plan estimate in status draft."""
    return QueryPlanEstimate(
        code=code,
        title=title,
        amount=0.0,
        margin=0.0,
        ratio=0.0,
        freshness_hours=0,
        starts_at=0,
        status=QueryPlanEstimateStatus.DRAFT,
    )


class QueryPlanEstimateRule(Protocol):
    """A rule a query plan estimate must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanEstimate) -> list[str]: ...


@dataclass
class QueryPlanEstimateMarginRangeRule:
    min: float
    max: float

    def check(self, item: QueryPlanEstimate) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class QueryPlanEstimateRequiredTitleRule:
    message: str

    def check(self, item: QueryPlanEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanEstimateRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanEstimateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanEstimate) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanEstimateValidator:
    """Runs every rule of a query plan estimate."""

    rules: list[QueryPlanEstimateRule]

    def validate(self, item: QueryPlanEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_estimate_validator() -> QueryPlanEstimateValidator:
    return QueryPlanEstimateValidator(
        rules=[QueryPlanEstimateMarginRangeRule(min=7.2, max=3880.8), QueryPlanEstimateRequiredTitleRule(message="query plan estimate needs a value"), QueryPlanEstimateRequiredCodeRule(message="query plan estimate needs a value"), QueryPlanEstimateFreshnessHoursRangeRule(min=255, max=3600)],
    )


class QueryPlanEstimateStore(Protocol):
    """Keeps query plan estimates by code."""

    def find(self, code: str) -> QueryPlanEstimate | None: ...

    def save(self, item: QueryPlanEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanEstimate]: ...


@dataclass
class MemoryQueryPlanEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanEstimate]
    order: list[str]

    def find(self, code: str) -> QueryPlanEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanEstimate) -> None:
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

    def list(self) -> list[QueryPlanEstimate]:
        out: list[QueryPlanEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_estimate_store() -> QueryPlanEstimateStore:
    return MemoryQueryPlanEstimateStore(items={}, order=[])


@dataclass
class CachedQueryPlanEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanEstimateStore
    entries: dict[str, QueryPlanEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanEstimate]:
        return self.inner.list()


def new_cached_query_plan_estimate_store(
    inner: MemoryQueryPlanEstimateStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanEstimateStore:
    return CachedQueryPlanEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanEstimateQuery:
    """Selects query plan estimates. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanEstimate]) -> list[QueryPlanEstimate]:
        matched: list[QueryPlanEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_estimates(
    store: QueryPlanEstimateStore,
    query: QueryPlanEstimateQuery,
) -> list[QueryPlanEstimate]:
    return query.apply(store.list())


class QueryPlanEstimateStep(Protocol):
    """One step of the query plan estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanEstimate, value: float) -> float: ...


@dataclass
class QueryPlanEstimateRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: QueryPlanEstimate, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class PercentQueryPlanEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleQueryPlanEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: QueryPlanEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingQueryPlanEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanEstimateEngine:
    """Runs the query plan estimate steps in order and keeps a trace of each."""

    steps: list[QueryPlanEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryPlanEstimate) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[QueryPlanEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_plan_estimate_engine() -> QueryPlanEstimateEngine:
    return QueryPlanEstimateEngine(
        steps=[QueryPlanEstimateRatioOffsetAdjuster(weight=1.61), PercentQueryPlanEstimateAdjuster(percent=2.5), TitleQueryPlanEstimateAdjuster(factors={"online": 0.99}), RoundingQueryPlanEstimateAdjuster(step=0.5)],
        trace=[],
        floor=2.6,
        ceiling=4888.8,
    )


@dataclass
class QueryPlanEstimateView:
    """How screens and exports show a query plan estimate."""

    code_text: str
    title: str
    amount_text: str
    margin: str
    ratio: str
    freshness_hours: str
    starts_at_text: str
    status_label: str


def to_query_plan_estimate_view(item: QueryPlanEstimate) -> QueryPlanEstimateView:
    return QueryPlanEstimateView(
        code_text=item.code,
        title=item.title,
        amount_text=format(item.amount, ".2f"),
        margin=format(item.margin, ".2f"),
        ratio=format(item.ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_estimate_views(items: list[QueryPlanEstimate]) -> list[QueryPlanEstimateView]:
    views: list[QueryPlanEstimateView] = []
    for item in items:
        views.append(to_query_plan_estimate_view(item))
    return views


def sum_query_plan_estimate_view(view: QueryPlanEstimateView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_margin = float(view.margin)
    parsed_ratio = float(view.ratio)
    return parsed_amount + parsed_margin + parsed_ratio


def query_plan_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_query_plan_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_view_windows_for_estimate(items: list[ViewWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_query_plan_estimates_from_window(items: list[ViewWindow]) -> list[QueryPlanEstimate]:
    out: list[QueryPlanEstimate] = []
    for item in items:
        derived = new_query_plan_estimate(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_query_plan_estimate(item: QueryPlanEstimate) -> str:
    return view_window_bucket(item.net_value())


def summarize_measure_slots_for_estimate(items: list[MeasureSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_query_plan_estimates_from_slot(items: list[MeasureSlot]) -> list[QueryPlanEstimate]:
    out: list[QueryPlanEstimate] = []
    for item in items:
        derived = new_query_plan_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_query_plan_estimate(item: QueryPlanEstimate) -> str:
    return classify_measure_tier(item.net_value())
