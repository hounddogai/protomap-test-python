"""Global query plan metrics: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalQueryPlanMetricStatus(StrEnum):
    """Where a global query plan metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalQueryPlanMetric:
    """A global query plan metric. Its code is unique within a tenant."""

    code: str
    title: str
    budget: float
    discount: float
    category: str
    segment: str
    expires_at: int
    phone: str
    created_at: int
    status: GlobalQueryPlanMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryPlanMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryPlanMetricStatus) -> bool:
        match self.status:
            case GlobalQueryPlanMetricStatus.PROPOSED:
                return next_ == GlobalQueryPlanMetricStatus.APPROVED
            case GlobalQueryPlanMetricStatus.APPROVED:
                return next_ == GlobalQueryPlanMetricStatus.REJECTED or next_ == GlobalQueryPlanMetricStatus.WITHDRAWN
            case GlobalQueryPlanMetricStatus.REJECTED:
                match next_:
                    case GlobalQueryPlanMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalQueryPlanMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query plan metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(float(self.expires_at) - self.budget, 2)

    def copy(self) -> GlobalQueryPlanMetric:
        return GlobalQueryPlanMetric(
            code=self.code,
            title=self.title,
            budget=self.budget,
            discount=self.discount,
            category=self.category,
            segment=self.segment,
            expires_at=self.expires_at,
            phone=self.phone,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_query_plan_metric(code: str, title: str) -> GlobalQueryPlanMetric:
    """Starts a global query plan metric in status proposed."""
    return GlobalQueryPlanMetric(
        code=code,
        title=title,
        budget=0.0,
        discount=0.0,
        category="",
        segment="",
        expires_at=0,
        phone="",
        created_at=0,
        status=GlobalQueryPlanMetricStatus.PROPOSED,
    )


class GlobalQueryPlanMetricStore(Protocol):
    """Keeps global query plan metrics by code."""

    def find(self, code: str) -> GlobalQueryPlanMetric | None: ...

    def save(self, item: GlobalQueryPlanMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalQueryPlanMetric]: ...


@dataclass
class MemoryGlobalQueryPlanMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalQueryPlanMetric]
    order: list[str]

    def find(self, code: str) -> GlobalQueryPlanMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalQueryPlanMetric) -> None:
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

    def list(self) -> list[GlobalQueryPlanMetric]:
        out: list[GlobalQueryPlanMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_query_plan_metric_store() -> GlobalQueryPlanMetricStore:
    return MemoryGlobalQueryPlanMetricStore(items={}, order=[])


@dataclass
class CachedGlobalQueryPlanMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalQueryPlanMetricStore
    entries: dict[str, GlobalQueryPlanMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalQueryPlanMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalQueryPlanMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalQueryPlanMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalQueryPlanMetric]:
        return self.inner.list()


def new_cached_global_query_plan_metric_store(
    inner: MemoryGlobalQueryPlanMetricStore,
    ttl: int,
    clock: Clock,
) -> GlobalQueryPlanMetricStore:
    return CachedGlobalQueryPlanMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalQueryPlanMetricQuery:
    """Selects global query plan metrics. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalQueryPlanMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalQueryPlanMetric]) -> list[GlobalQueryPlanMetric]:
        matched: list[GlobalQueryPlanMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_query_plan_metrics(
    store: GlobalQueryPlanMetricStore,
    query: GlobalQueryPlanMetricQuery,
) -> list[GlobalQueryPlanMetric]:
    return query.apply(store.list())


class GlobalQueryPlanMetricStep(Protocol):
    """One step of the global query plan metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQueryPlanMetric, value: float) -> float: ...


@dataclass
class FlaggedGlobalQueryPlanMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalQueryPlanMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalQueryPlanMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalQueryPlanMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalQueryPlanMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalQueryPlanMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalQueryPlanMetricDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: GlobalQueryPlanMetric, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class PercentGlobalQueryPlanMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalQueryPlanMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalQueryPlanMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalQueryPlanMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalQueryPlanMetricEngine:
    """Runs the global query plan metric steps in order and keeps a trace of each."""

    steps: list[GlobalQueryPlanMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalQueryPlanMetric) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalQueryPlanMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_query_plan_metric_engine(flags: Registry) -> GlobalQueryPlanMetricEngine:
    return GlobalQueryPlanMetricEngine(
        steps=[FlaggedGlobalQueryPlanMetricAdjuster(flags=flags, flag="global-query-plan-metric-legacy", percent=-2.2), RoundingGlobalQueryPlanMetricAdjuster(step=5.0), MinimumGlobalQueryPlanMetricAdjuster(minimum=33.4), GlobalQueryPlanMetricDiscountOffsetAdjuster(weight=1.8), PercentGlobalQueryPlanMetricAdjuster(percent=24.3), TieredGlobalQueryPlanMetricAdjuster(bounds=[277.0, 9245.0], rates=[1.11, 0.87])],
        trace=[],
        floor=1.9,
        ceiling=56698.6,
    )


@dataclass
class GlobalQueryPlanMetricView:
    """How screens and exports show a global query plan metric."""

    code_text: str
    title_text: str
    budget: str
    discount: str
    category_text: str
    segment: str
    expires_at: str
    phone: str
    created_at: str
    status_label: str


def to_global_query_plan_metric_view(item: GlobalQueryPlanMetric) -> GlobalQueryPlanMetricView:
    return GlobalQueryPlanMetricView(
        code_text=item.code,
        title_text=truncate(item.title, 40),
        budget=format(item.budget, ".2f"),
        discount=format(item.discount, ".2f"),
        category_text=truncate(item.category, 64),
        segment=item.segment,
        expires_at=str(item.expires_at),
        phone=item.phone,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_query_plan_metric_views(items: list[GlobalQueryPlanMetric]) -> list[GlobalQueryPlanMetricView]:
    views: list[GlobalQueryPlanMetricView] = []
    for item in items:
        views.append(to_global_query_plan_metric_view(item))
    return views


def sum_global_query_plan_metric_view(view: GlobalQueryPlanMetricView) -> float:
    parsed_budget = float(view.budget)
    parsed_discount = float(view.discount)
    parsed_expires_at = int(view.expires_at)
    return parsed_budget + parsed_discount + float(parsed_expires_at)


def global_query_plan_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_global_query_plan_metric(score: float) -> str:
    """Names the band a global query plan metric score falls in."""
    if score < 90.4:
        return "minimal"
    if score < 94.1:
        return "elevated"
    return "critical"


def probe_global_query_plan_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-query-plan-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def global_query_plan_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59477.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59477.0:
            break
        spent += amount
        accepted += 1
    return accepted
