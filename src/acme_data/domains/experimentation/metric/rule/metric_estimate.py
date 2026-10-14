"""Metric estimates: the record, its stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MetricEstimateStatus(StrEnum):
    """Where a metric estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MetricEstimate:
    """A metric estimate as the metric team keeps it."""

    code: str
    label: str
    visible: bool
    floor_value: float
    schema_version: int
    sequence: int
    row_count: int
    quantity: int
    null_ratio: float
    starts_at: int
    attributes: dict[str, str]
    status: MetricEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MetricEstimateStatus) -> bool:
        match self.status:
            case MetricEstimateStatus.PLANNED:
                match next_:
                    case MetricEstimateStatus.COMPLETED:
                        return True
                return False
            case MetricEstimateStatus.SCHEDULED:
                match next_:
                    case MetricEstimateStatus.IN_PROGRESS | MetricEstimateStatus.COMPLETED:
                        return True
                return False
            case MetricEstimateStatus.IN_PROGRESS:
                return next_ == MetricEstimateStatus.CANCELLED
            case MetricEstimateStatus.COMPLETED:
                match next_:
                    case MetricEstimateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.sequence) * self.null_ratio, 2)

    def copy(self) -> MetricEstimate:
        return MetricEstimate(
            code=self.code,
            label=self.label,
            visible=self.visible,
            floor_value=self.floor_value,
            schema_version=self.schema_version,
            sequence=self.sequence,
            row_count=self.row_count,
            quantity=self.quantity,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_metric_estimate(code: str, label: str) -> MetricEstimate:
    """Starts a metric estimate in status planned."""
    return MetricEstimate(
        code=code,
        label=label,
        visible=False,
        floor_value=0.0,
        schema_version=0,
        sequence=0,
        row_count=0,
        quantity=0,
        null_ratio=0.0,
        starts_at=0,
        attributes={},
        status=MetricEstimateStatus.PLANNED,
    )


class MetricEstimateStore(Protocol):
    """Keeps metric estimates by code."""

    def find(self, code: str) -> MetricEstimate | None: ...

    def save(self, item: MetricEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricEstimate]: ...


@dataclass
class MemoryMetricEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricEstimate]
    order: list[str]

    def find(self, code: str) -> MetricEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricEstimate) -> None:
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

    def list(self) -> list[MetricEstimate]:
        out: list[MetricEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_estimate_store() -> MetricEstimateStore:
    return MemoryMetricEstimateStore(items={}, order=[])


@dataclass
class CachedMetricEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricEstimateStore
    entries: dict[str, MetricEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricEstimate]:
        return self.inner.list()


def new_cached_metric_estimate_store(
    inner: MemoryMetricEstimateStore,
    ttl: int,
    clock: Clock,
) -> MetricEstimateStore:
    return CachedMetricEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricEstimateQuery:
    """Selects metric estimates. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricEstimate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricEstimate]) -> list[MetricEstimate]:
        matched: list[MetricEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_estimates(store: MetricEstimateStore, query: MetricEstimateQuery) -> list[MetricEstimate]:
    return query.apply(store.list())


@dataclass
class MetricEstimateView:
    """How screens and exports show a metric estimate."""

    code: str
    label: str
    visible_text: str
    floor_value_text: str
    schema_version: str
    sequence: str
    row_count: str
    quantity: str
    null_ratio_text: str
    starts_at_text: str
    status_label: str


def to_metric_estimate_view(item: MetricEstimate) -> MetricEstimateView:
    return MetricEstimateView(
        code=truncate(item.code, 120),
        label=item.label,
        visible_text=f"{item.visible}",
        floor_value_text=format(item.floor_value, ".2f"),
        schema_version=str(item.schema_version),
        sequence=str(item.sequence),
        row_count=str(item.row_count),
        quantity=str(item.quantity),
        null_ratio_text=format(item.null_ratio, ".2f"),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_metric_estimate_views(items: list[MetricEstimate]) -> list[MetricEstimateView]:
    views: list[MetricEstimateView] = []
    for item in items:
        views.append(to_metric_estimate_view(item))
    return views


def sum_metric_estimate_view(view: MetricEstimateView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_schema_version = int(view.schema_version)
    parsed_sequence = int(view.sequence)
    return parsed_floor_value + float(parsed_schema_version) + float(parsed_sequence)


@dataclass
class MetricEstimateReport:
    """Totals of metric estimates by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_metric_estimate_report(title: str, items: list[MetricEstimate], clock: Clock) -> MetricEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return MetricEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def metric_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_metric_estimate_code(code: str) -> str:
    """Puts a metric estimate code in its canonical ME- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ME-"):
        return clean
    return f"ME-{clean.replace(' ', '-')}"


def classify_metric_estimate(score: float) -> str:
    """Names the band a metric estimate score falls in."""
    if score < 62.6:
        return "critical"
    if score < 91.6:
        return "elevated"
    return "minimal"
