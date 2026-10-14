"""Query cost variances: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class QueryCostVarianceStatus(StrEnum):
    """Where a query cost variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class QueryCostVariance:
    """One query cost variance, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    window_days: int
    drift: float
    feature_name: str
    summary: str
    created_at: int
    status: QueryCostVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: QueryCostVarianceStatus) -> bool:
        match self.status:
            case QueryCostVarianceStatus.DRAFT:
                return next_ == QueryCostVarianceStatus.ACTIVE or next_ == QueryCostVarianceStatus.CLOSED
            case QueryCostVarianceStatus.PENDING:
                return next_ == QueryCostVarianceStatus.SUSPENDED or next_ == QueryCostVarianceStatus.CLOSED
            case QueryCostVarianceStatus.ACTIVE:
                match next_:
                    case QueryCostVarianceStatus.SUSPENDED | QueryCostVarianceStatus.CLOSED:
                        return True
                return False
            case QueryCostVarianceStatus.SUSPENDED:
                return next_ == QueryCostVarianceStatus.CLOSED
        return False

    def move_to(self, next_: QueryCostVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.created_at) - self.drift, 2)

    def copy(self) -> QueryCostVariance:
        return QueryCostVariance(
            code=self.code,
            name=self.name,
            version=self.version,
            window_days=self.window_days,
            drift=self.drift,
            feature_name=self.feature_name,
            summary=self.summary,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_cost_variance(code: str, name: str) -> QueryCostVariance:
    """Starts a query cost variance in status draft."""
    return QueryCostVariance(
        code=code,
        name=name,
        version=0,
        window_days=0,
        drift=0.0,
        feature_name="",
        summary="",
        created_at=0,
        status=QueryCostVarianceStatus.DRAFT,
    )


class QueryCostVarianceStore(Protocol):
    """Keeps query cost variances by code."""

    def find(self, code: str) -> QueryCostVariance | None: ...

    def save(self, item: QueryCostVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostVariance]: ...


@dataclass
class MemoryQueryCostVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostVariance]
    order: list[str]

    def find(self, code: str) -> QueryCostVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostVariance) -> None:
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

    def list(self) -> list[QueryCostVariance]:
        out: list[QueryCostVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_variance_store() -> QueryCostVarianceStore:
    return MemoryQueryCostVarianceStore(items={}, order=[])


@dataclass
class CachedQueryCostVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostVarianceStore
    entries: dict[str, QueryCostVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostVariance]:
        return self.inner.list()


def new_cached_query_cost_variance_store(
    inner: MemoryQueryCostVarianceStore,
    ttl: int,
    clock: Clock,
) -> QueryCostVarianceStore:
    return CachedQueryCostVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostVarianceQuery:
    """Selects query cost variances. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostVariance]) -> list[QueryCostVariance]:
        matched: list[QueryCostVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_variances(
    store: QueryCostVarianceStore,
    query: QueryCostVarianceQuery,
) -> list[QueryCostVariance]:
    return query.apply(store.list())


class QueryCostVarianceFactor(Protocol):
    """One step of the query cost variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostVariance, value: float) -> float: ...


@dataclass
class RoundingQueryCostVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumQueryCostVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryCostVarianceCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: QueryCostVariance, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class NameQueryCostVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: QueryCostVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class QueryCostVarianceEngine:
    """Runs the query cost variance steps in order and keeps a trace of each."""

    steps: list[QueryCostVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryCostVariance) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[QueryCostVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_cost_variance_engine() -> QueryCostVarianceEngine:
    return QueryCostVarianceEngine(
        steps=[RoundingQueryCostVarianceAdjuster(step=0.1), MinimumQueryCostVarianceAdjuster(minimum=45.6), QueryCostVarianceCreatedAtOffsetAdjuster(weight=1.37), NameQueryCostVarianceAdjuster(factors={"east": 0.86, "central": 1.3})],
        trace=[],
        floor=2.9,
        ceiling=35977.3,
    )


@dataclass
class QueryCostVarianceView:
    """How screens and exports show a query cost variance."""

    code: str
    name_text: str
    version_text: str
    window_days: str
    drift: str
    feature_name: str
    summary: str
    created_at: str
    status_label: str


def to_query_cost_variance_view(item: QueryCostVariance) -> QueryCostVarianceView:
    return QueryCostVarianceView(
        code=item.code,
        name_text=item.name,
        version_text=str(item.version),
        window_days=str(item.window_days),
        drift=format(item.drift, ".2f"),
        feature_name=item.feature_name,
        summary=item.summary,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_variance_views(items: list[QueryCostVariance]) -> list[QueryCostVarianceView]:
    views: list[QueryCostVarianceView] = []
    for item in items:
        views.append(to_query_cost_variance_view(item))
    return views


def sum_query_cost_variance_view(view: QueryCostVarianceView) -> float:
    parsed_version = int(view.version_text)
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift)
    return float(parsed_version) + float(parsed_window_days) + parsed_drift


def query_cost_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def query_cost_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
