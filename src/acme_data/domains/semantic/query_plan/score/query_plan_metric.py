"""Query plan metrics: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.bundle.measure_bundle import normalize_measure_bundle_code
from acme_data.domains.semantic.measure.bundle.pending_measure_bundle import PendingMeasureBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class QueryPlanMetricStatus(StrEnum):
    """Where a query plan metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryPlanMetric:
    """The record of a query plan metric and its current status."""

    code: str
    label: str
    freshness_hours: int
    dataset_id: str
    accuracy: float
    attempts: int
    grace_days: int
    region: str
    updated_at: int
    starts_at: int
    status: QueryPlanMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanMetricStatus) -> bool:
        match self.status:
            case QueryPlanMetricStatus.PLANNED:
                return next_ == QueryPlanMetricStatus.CANCELLED
            case QueryPlanMetricStatus.SCHEDULED:
                match next_:
                    case QueryPlanMetricStatus.COMPLETED:
                        return True
                return False
            case QueryPlanMetricStatus.IN_PROGRESS:
                return next_ == QueryPlanMetricStatus.COMPLETED or next_ == QueryPlanMetricStatus.CANCELLED
            case QueryPlanMetricStatus.COMPLETED:
                return next_ == QueryPlanMetricStatus.CANCELLED
        return False

    def move_to(self, next_: QueryPlanMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'query plan metric'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.updated_at) - float(self.freshness_hours), 2)

    def copy(self) -> QueryPlanMetric:
        return QueryPlanMetric(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            dataset_id=self.dataset_id,
            accuracy=self.accuracy,
            attempts=self.attempts,
            grace_days=self.grace_days,
            region=self.region,
            updated_at=self.updated_at,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_query_plan_metric(code: str, label: str) -> QueryPlanMetric:
    """Starts a query plan metric in status planned."""
    return QueryPlanMetric(
        code=code,
        label=label,
        freshness_hours=0,
        dataset_id="",
        accuracy=0.0,
        attempts=0,
        grace_days=0,
        region="",
        updated_at=0,
        starts_at=0,
        status=QueryPlanMetricStatus.PLANNED,
    )


class QueryPlanMetricRule(Protocol):
    """A rule a query plan metric must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanMetric) -> list[str]: ...


@dataclass
class QueryPlanMetricRequiredLabelRule:
    message: str

    def check(self, item: QueryPlanMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanMetricCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanMetricRegionLengthRule:
    max_length: int

    def check(self, item: QueryPlanMetric) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanMetricGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: QueryPlanMetric) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryPlanMetricRequiredRegionRule:
    message: str

    def check(self, item: QueryPlanMetric) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanMetricValidator:
    """Runs every rule of a query plan metric."""

    rules: list[QueryPlanMetricRule]

    def validate(self, item: QueryPlanMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryPlanMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_metric_validator() -> QueryPlanMetricValidator:
    return QueryPlanMetricValidator(
        rules=[QueryPlanMetricRequiredLabelRule(message="query plan metric needs an entry"), QueryPlanMetricCodePrefixRule(prefix="OPS"), QueryPlanMetricRegionLengthRule(max_length=80), QueryPlanMetricGraceDaysRangeRule(min=3600, max=3600), QueryPlanMetricRequiredRegionRule(message="query plan metric needs a value")],
    )


class QueryPlanMetricStore(Protocol):
    """Keeps query plan metrics by code."""

    def find(self, code: str) -> QueryPlanMetric | None: ...

    def save(self, item: QueryPlanMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanMetric]: ...


@dataclass
class MemoryQueryPlanMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanMetric]
    order: list[str]

    def find(self, code: str) -> QueryPlanMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanMetric) -> None:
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

    def list(self) -> list[QueryPlanMetric]:
        out: list[QueryPlanMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_metric_store() -> QueryPlanMetricStore:
    return MemoryQueryPlanMetricStore(items={}, order=[])


@dataclass
class CachedQueryPlanMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanMetricStore
    entries: dict[str, QueryPlanMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanMetric]:
        return self.inner.list()


def new_cached_query_plan_metric_store(
    inner: MemoryQueryPlanMetricStore,
    ttl: int,
    clock: Clock,
) -> QueryPlanMetricStore:
    return CachedQueryPlanMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanMetricQuery:
    """Selects query plan metrics. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanMetric]) -> list[QueryPlanMetric]:
        matched: list[QueryPlanMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_metrics(store: QueryPlanMetricStore, query: QueryPlanMetricQuery) -> list[QueryPlanMetric]:
    return query.apply(store.list())


@dataclass
class QueryPlanMetricView:
    """How screens and exports show a query plan metric."""

    code: str
    label: str
    freshness_hours_text: str
    dataset_id: str
    accuracy_text: str
    attempts_text: str
    grace_days_text: str
    region: str
    updated_at: str
    starts_at_text: str
    status_label: str


def to_query_plan_metric_view(item: QueryPlanMetric) -> QueryPlanMetricView:
    return QueryPlanMetricView(
        code=item.code,
        label=item.label,
        freshness_hours_text=str(item.freshness_hours),
        dataset_id=item.dataset_id,
        accuracy_text=format(item.accuracy, ".2f"),
        attempts_text=str(item.attempts),
        grace_days_text=str(item.grace_days),
        region=truncate(item.region, 80),
        updated_at=str(item.updated_at),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_metric_views(items: list[QueryPlanMetric]) -> list[QueryPlanMetricView]:
    views: list[QueryPlanMetricView] = []
    for item in items:
        views.append(to_query_plan_metric_view(item))
    return views


def sum_query_plan_metric_view(view: QueryPlanMetricView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_accuracy = float(view.accuracy_text)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_freshness_hours) + parsed_accuracy + float(parsed_attempts)


@dataclass
class QueryPlanMetricCoordinator:
    """Moves query plan metrics through their life cycle and keeps a journal of what it did."""

    store: QueryPlanMetricStore
    validator: QueryPlanMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanMetricStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanMetricStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_query_plan_metric_coordinator(store: QueryPlanMetricStore, clock: Clock) -> QueryPlanMetricCoordinator:
    return QueryPlanMetricCoordinator(
        store=store,
        validator=default_query_plan_metric_validator(),
        clock=clock,
        journal=[],
    )


def normalize_query_plan_metric_code(code: str) -> str:
    """Puts a query plan metric code in its canonical QPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPM-"):
        return clean
    return f"QPM-{clean.replace(' ', '-')}"


def query_plan_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def query_plan_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_pending_measure_bundles_for_metric(items: list[PendingMeasureBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_query_plan_metrics_from_bundle(items: list[PendingMeasureBundle]) -> list[QueryPlanMetric]:
    out: list[QueryPlanMetric] = []
    for item in items:
        derived = new_query_plan_metric(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_query_plan_metric(item: QueryPlanMetric) -> str:
    return normalize_measure_bundle_code(item.code)
