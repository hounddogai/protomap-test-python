"""Lenient measure metrics: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_reservation.seasonal_query_plan_forecast import (
    SeasonalQueryPlanForecast,
)
from acme_data.domains.semantic.query_plan.plan_reservation.strict_query_plan_reservation import (
    classify_strict_query_plan_reservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientMeasureMetricStatus(StrEnum):
    """Where a lenient measure metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientMeasureMetric:
    """A lenient measure metric. Its code is unique within a tenant."""

    code: str
    label: str
    attempts: int
    maximum: float
    name: str
    partition: str
    status: LenientMeasureMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMeasureMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientMeasureMetricStatus) -> bool:
        match self.status:
            case LenientMeasureMetricStatus.REQUESTED:
                match next_:
                    case LenientMeasureMetricStatus.REVOKED:
                        return True
                return False
            case LenientMeasureMetricStatus.GRANTED:
                match next_:
                    case LenientMeasureMetricStatus.REVOKED | LenientMeasureMetricStatus.EXPIRED:
                        return True
                return False
            case LenientMeasureMetricStatus.REVOKED:
                match next_:
                    case LenientMeasureMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMeasureMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient measure metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient measure metric'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.attempts) - self.maximum, 2)

    def copy(self) -> LenientMeasureMetric:
        return LenientMeasureMetric(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            maximum=self.maximum,
            name=self.name,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_measure_metric(code: str, label: str) -> LenientMeasureMetric:
    """Starts a lenient measure metric in status requested."""
    return LenientMeasureMetric(
        code=code,
        label=label,
        attempts=0,
        maximum=0.0,
        name="",
        partition="",
        status=LenientMeasureMetricStatus.REQUESTED,
    )


class LenientMeasureMetricStore(Protocol):
    """Keeps lenient measure metrics by code."""

    def find(self, code: str) -> LenientMeasureMetric | None: ...

    def save(self, item: LenientMeasureMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMeasureMetric]: ...


@dataclass
class MemoryLenientMeasureMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMeasureMetric]
    order: list[str]

    def find(self, code: str) -> LenientMeasureMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMeasureMetric) -> None:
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

    def list(self) -> list[LenientMeasureMetric]:
        out: list[LenientMeasureMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_measure_metric_store() -> LenientMeasureMetricStore:
    return MemoryLenientMeasureMetricStore(items={}, order=[])


@dataclass
class CachedLenientMeasureMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMeasureMetricStore
    entries: dict[str, LenientMeasureMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMeasureMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMeasureMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMeasureMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMeasureMetric]:
        return self.inner.list()


def new_cached_lenient_measure_metric_store(
    inner: MemoryLenientMeasureMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientMeasureMetricStore:
    return CachedLenientMeasureMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMeasureMetricQuery:
    """Selects lenient measure metrics. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMeasureMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMeasureMetric]) -> list[LenientMeasureMetric]:
        matched: list[LenientMeasureMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_measure_metrics(
    store: LenientMeasureMetricStore,
    query: LenientMeasureMetricQuery,
) -> list[LenientMeasureMetric]:
    return query.apply(store.list())


def lenient_measure_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def lenient_measure_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11766.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11766.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_measure_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_measure_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_seasonal_query_plan_forecasts_for_metric(items: list[SeasonalQueryPlanForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_lenient_measure_metrics_from_forecast(
    items: list[SeasonalQueryPlanForecast],
) -> list[LenientMeasureMetric]:
    out: list[LenientMeasureMetric] = []
    for item in items:
        derived = new_lenient_measure_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def reconcile_lenient_measure_metric(item: LenientMeasureMetric) -> str:
    return classify_strict_query_plan_reservation(item.net_exposure())
