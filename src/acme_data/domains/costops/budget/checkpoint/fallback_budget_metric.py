"""Fallback budget metrics: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.batch.fallback_warehouse_credit_batch import (
    FallbackWarehouseCreditBatch,
)
from acme_data.domains.costops.warehouse_credit.batch.global_warehouse_credit_budget import (
    global_warehouse_credit_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FallbackBudgetMetricStatus(StrEnum):
    """Where a fallback budget metric is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackBudgetMetric:
    """A fallback budget metric as the budget team keeps it."""

    code: str
    name: str
    segment: str
    schema_version: int
    category: str
    maximum: float
    grace_days: int
    budget: float
    updated_at: int
    status: FallbackBudgetMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackBudgetMetricStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackBudgetMetricStatus) -> bool:
        match self.status:
            case FallbackBudgetMetricStatus.NEW:
                match next_:
                    case FallbackBudgetMetricStatus.QUEUED:
                        return True
                return False
            case FallbackBudgetMetricStatus.QUEUED:
                match next_:
                    case FallbackBudgetMetricStatus.RUNNING | FallbackBudgetMetricStatus.DONE:
                        return True
                return False
            case FallbackBudgetMetricStatus.RUNNING:
                match next_:
                    case FallbackBudgetMetricStatus.FAILED:
                        return True
                return False
            case FallbackBudgetMetricStatus.DONE:
                match next_:
                    case FallbackBudgetMetricStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackBudgetMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback budget metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) + self.maximum, 2)

    def copy(self) -> FallbackBudgetMetric:
        return FallbackBudgetMetric(
            code=self.code,
            name=self.name,
            segment=self.segment,
            schema_version=self.schema_version,
            category=self.category,
            maximum=self.maximum,
            grace_days=self.grace_days,
            budget=self.budget,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_budget_metric(code: str, name: str) -> FallbackBudgetMetric:
    """Starts a fallback budget metric in status new."""
    return FallbackBudgetMetric(
        code=code,
        name=name,
        segment="",
        schema_version=0,
        category="",
        maximum=0.0,
        grace_days=0,
        budget=0.0,
        updated_at=0,
        status=FallbackBudgetMetricStatus.NEW,
    )


class FallbackBudgetMetricRule(Protocol):
    """A rule a fallback budget metric must pass. Check returns its problems, or none."""

    def check(self, item: FallbackBudgetMetric) -> list[str]: ...


@dataclass
class FallbackBudgetMetricMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackBudgetMetric) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class FallbackBudgetMetricRequiredSegmentRule:
    message: str

    def check(self, item: FallbackBudgetMetric) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackBudgetMetricRequiredCodeRule:
    message: str

    def check(self, item: FallbackBudgetMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackBudgetMetricValidator:
    """Runs every rule of a fallback budget metric."""

    rules: list[FallbackBudgetMetricRule]

    def validate(self, item: FallbackBudgetMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackBudgetMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackBudgetMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_budget_metric_validator() -> FallbackBudgetMetricValidator:
    return FallbackBudgetMetricValidator(
        rules=[FallbackBudgetMetricMaximumRangeRule(min=0.4, max=346.9), FallbackBudgetMetricRequiredSegmentRule(message="fallback budget metric needs this field"), FallbackBudgetMetricRequiredCodeRule(message="fallback budget metric needs an entry")],
    )


class FallbackBudgetMetricStore(Protocol):
    """Keeps fallback budget metrics by code."""

    def find(self, code: str) -> FallbackBudgetMetric | None: ...

    def save(self, item: FallbackBudgetMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackBudgetMetric]: ...


@dataclass
class MemoryFallbackBudgetMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackBudgetMetric]
    order: list[str]

    def find(self, code: str) -> FallbackBudgetMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackBudgetMetric) -> None:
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

    def list(self) -> list[FallbackBudgetMetric]:
        out: list[FallbackBudgetMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_budget_metric_store() -> FallbackBudgetMetricStore:
    return MemoryFallbackBudgetMetricStore(items={}, order=[])


@dataclass
class CachedFallbackBudgetMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackBudgetMetricStore
    entries: dict[str, FallbackBudgetMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackBudgetMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackBudgetMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackBudgetMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackBudgetMetric]:
        return self.inner.list()


def new_cached_fallback_budget_metric_store(
    inner: MemoryFallbackBudgetMetricStore,
    ttl: int,
    clock: Clock,
) -> FallbackBudgetMetricStore:
    return CachedFallbackBudgetMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackBudgetMetricQuery:
    """Selects fallback budget metrics. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackBudgetMetric) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackBudgetMetric]) -> list[FallbackBudgetMetric]:
        matched: list[FallbackBudgetMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_budget_metrics(
    store: FallbackBudgetMetricStore,
    query: FallbackBudgetMetricQuery,
) -> list[FallbackBudgetMetric]:
    return query.apply(store.list())


def fallback_budget_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_budget_metric(score: float) -> str:
    """Names the band a fallback budget metric score falls in."""
    if score < 14.3:
        return "high"
    if score < 67.4:
        return "minimal"
    if score < 90.1:
        return "elevated"
    return "medium"


def fallback_budget_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def fallback_budget_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34638.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34638.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_warehouse_credit_batches_for_metric(
    items: list[FallbackWarehouseCreditBatch],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_fallback_budget_metrics_from_batch(
    items: list[FallbackWarehouseCreditBatch],
) -> list[FallbackBudgetMetric]:
    out: list[FallbackBudgetMetric] = []
    for item in items:
        derived = new_fallback_budget_metric(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_fallback_budget_metric(item: FallbackBudgetMetric) -> str:
    return global_warehouse_credit_budget_bucket(item.adjusted_exposure())
