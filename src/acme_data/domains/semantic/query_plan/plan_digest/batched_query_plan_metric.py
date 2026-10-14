"""Batched query plan metrics: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedQueryPlanMetricStatus(StrEnum):
    """Where a batched query plan metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedQueryPlanMetric:
    """The record of a batched query plan metric and its current status."""

    code: str
    label: str
    discount: float
    accuracy: float
    floor_value: float
    region: str
    timezone: str
    status: BatchedQueryPlanMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedQueryPlanMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedQueryPlanMetricStatus) -> bool:
        match self.status:
            case BatchedQueryPlanMetricStatus.PROPOSED:
                match next_:
                    case BatchedQueryPlanMetricStatus.REJECTED | BatchedQueryPlanMetricStatus.WITHDRAWN:
                        return True
                return False
            case BatchedQueryPlanMetricStatus.APPROVED:
                return next_ == BatchedQueryPlanMetricStatus.REJECTED
            case BatchedQueryPlanMetricStatus.REJECTED:
                match next_:
                    case BatchedQueryPlanMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedQueryPlanMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched query plan metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_value(self) -> float:
        return round(self.discount * self.floor_value, 2)

    def copy(self) -> BatchedQueryPlanMetric:
        return BatchedQueryPlanMetric(
            code=self.code,
            label=self.label,
            discount=self.discount,
            accuracy=self.accuracy,
            floor_value=self.floor_value,
            region=self.region,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_query_plan_metric(code: str, label: str) -> BatchedQueryPlanMetric:
    """Starts a batched query plan metric in status proposed."""
    return BatchedQueryPlanMetric(
        code=code,
        label=label,
        discount=0.0,
        accuracy=0.0,
        floor_value=0.0,
        region="",
        timezone="",
        status=BatchedQueryPlanMetricStatus.PROPOSED,
    )


class BatchedQueryPlanMetricStore(Protocol):
    """Keeps batched query plan metrics by code."""

    def find(self, code: str) -> BatchedQueryPlanMetric | None: ...

    def save(self, item: BatchedQueryPlanMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedQueryPlanMetric]: ...


@dataclass
class MemoryBatchedQueryPlanMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedQueryPlanMetric]
    order: list[str]

    def find(self, code: str) -> BatchedQueryPlanMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedQueryPlanMetric) -> None:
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

    def list(self) -> list[BatchedQueryPlanMetric]:
        out: list[BatchedQueryPlanMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_query_plan_metric_store() -> BatchedQueryPlanMetricStore:
    return MemoryBatchedQueryPlanMetricStore(items={}, order=[])


@dataclass
class CachedBatchedQueryPlanMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedQueryPlanMetricStore
    entries: dict[str, BatchedQueryPlanMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedQueryPlanMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedQueryPlanMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedQueryPlanMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedQueryPlanMetric]:
        return self.inner.list()


def new_cached_batched_query_plan_metric_store(
    inner: MemoryBatchedQueryPlanMetricStore,
    ttl: int,
    clock: Clock,
) -> BatchedQueryPlanMetricStore:
    return CachedBatchedQueryPlanMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedQueryPlanMetricQuery:
    """Selects batched query plan metrics. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedQueryPlanMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedQueryPlanMetric]) -> list[BatchedQueryPlanMetric]:
        matched: list[BatchedQueryPlanMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_query_plan_metrics(
    store: BatchedQueryPlanMetricStore,
    query: BatchedQueryPlanMetricQuery,
) -> list[BatchedQueryPlanMetric]:
    return query.apply(store.list())


class BatchedQueryPlanMetricAdjuster(Protocol):
    """One step of the batched query plan metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedQueryPlanMetric, value: float) -> float: ...


@dataclass
class BatchedQueryPlanMetricDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: BatchedQueryPlanMetric, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CapBatchedQueryPlanMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedQueryPlanMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedQueryPlanMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedQueryPlanMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedBatchedQueryPlanMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedQueryPlanMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBatchedQueryPlanMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedQueryPlanMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedQueryPlanMetricEngine:
    """Runs the batched query plan metric steps in order and keeps a trace of each."""

    steps: list[BatchedQueryPlanMetricAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedQueryPlanMetric) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedQueryPlanMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_query_plan_metric_engine(flags: Registry) -> BatchedQueryPlanMetricEngine:
    return BatchedQueryPlanMetricEngine(
        steps=[BatchedQueryPlanMetricDiscountOffsetAdjuster(weight=0.59), CapBatchedQueryPlanMetricAdjuster(cap=38206.0), RoundingBatchedQueryPlanMetricAdjuster(step=5.0), FlaggedBatchedQueryPlanMetricAdjuster(flags=flags, flag="batched-query-plan-metric-capped", percent=8.3), PercentBatchedQueryPlanMetricAdjuster(percent=5.3)],
        trace=[],
        floor=0.7,
        ceiling=19370.7,
    )


@dataclass
class BatchedQueryPlanMetricView:
    """How screens and exports show a batched query plan metric."""

    code_text: str
    label_text: str
    discount_text: str
    accuracy: str
    floor_value: str
    region: str
    timezone_text: str
    status_label: str


def to_batched_query_plan_metric_view(item: BatchedQueryPlanMetric) -> BatchedQueryPlanMetricView:
    return BatchedQueryPlanMetricView(
        code_text=truncate(item.code, 40),
        label_text=item.label,
        discount_text=format(item.discount, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        region=item.region,
        timezone_text=truncate(item.timezone, 40),
        status_label=f"{item.status}".upper(),
    )


def to_batched_query_plan_metric_views(items: list[BatchedQueryPlanMetric]) -> list[BatchedQueryPlanMetricView]:
    views: list[BatchedQueryPlanMetricView] = []
    for item in items:
        views.append(to_batched_query_plan_metric_view(item))
    return views


def sum_batched_query_plan_metric_view(view: BatchedQueryPlanMetricView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_accuracy = float(view.accuracy)
    parsed_floor_value = float(view.floor_value)
    return parsed_discount + parsed_accuracy + parsed_floor_value


def batched_query_plan_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87735.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87735.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_query_plan_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_batched_query_plan_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-query-plan-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
