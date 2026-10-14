"""Metric batches: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class MetricBatchStatus(StrEnum):
    """Where a metric batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MetricBatch:
    """The record of a metric batch and its current status."""

    code: str
    label: str
    currency: str
    quantity: int
    category: str
    window_days: int
    null_ratio: float
    segment: str
    status: MetricBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MetricBatchStatus) -> bool:
        match self.status:
            case MetricBatchStatus.DRAFT:
                return next_ == MetricBatchStatus.PENDING or next_ == MetricBatchStatus.ACTIVE
            case MetricBatchStatus.PENDING:
                match next_:
                    case MetricBatchStatus.ACTIVE:
                        return True
                return False
            case MetricBatchStatus.ACTIVE:
                return next_ == MetricBatchStatus.SUSPENDED
            case MetricBatchStatus.SUSPENDED:
                match next_:
                    case MetricBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'metric batch'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.window_days) * float(self.quantity), 2)

    def copy(self) -> MetricBatch:
        return MetricBatch(
            code=self.code,
            label=self.label,
            currency=self.currency,
            quantity=self.quantity,
            category=self.category,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_metric_batch(code: str, label: str) -> MetricBatch:
    """Starts a metric batch in status draft."""
    return MetricBatch(
        code=code,
        label=label,
        currency="",
        quantity=0,
        category="",
        window_days=0,
        null_ratio=0.0,
        segment="",
        status=MetricBatchStatus.DRAFT,
    )


class MetricBatchStore(Protocol):
    """Keeps metric batches by code."""

    def find(self, code: str) -> MetricBatch | None: ...

    def save(self, item: MetricBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricBatch]: ...


@dataclass
class MemoryMetricBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricBatch]
    order: list[str]

    def find(self, code: str) -> MetricBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricBatch) -> None:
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

    def list(self) -> list[MetricBatch]:
        out: list[MetricBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_batch_store() -> MetricBatchStore:
    return MemoryMetricBatchStore(items={}, order=[])


@dataclass
class CachedMetricBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricBatchStore
    entries: dict[str, MetricBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricBatch]:
        return self.inner.list()


def new_cached_metric_batch_store(inner: MemoryMetricBatchStore, ttl: int, clock: Clock) -> MetricBatchStore:
    return CachedMetricBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricBatchQuery:
    """Selects metric batches. Empty fields match all."""

    category: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricBatch) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricBatch]) -> list[MetricBatch]:
        matched: list[MetricBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_batches(store: MetricBatchStore, query: MetricBatchQuery) -> list[MetricBatch]:
    return query.apply(store.list())


@dataclass
class MetricBatchView:
    """How screens and exports show a metric batch."""

    code: str
    label: str
    currency: str
    quantity: str
    category_text: str
    window_days: str
    null_ratio: str
    segment_text: str
    status_label: str


def to_metric_batch_view(item: MetricBatch) -> MetricBatchView:
    return MetricBatchView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 120),
        currency=item.currency,
        quantity=str(item.quantity),
        category_text=truncate(item.category, 40),
        window_days=str(item.window_days),
        null_ratio=format(item.null_ratio, ".2f"),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_metric_batch_views(items: list[MetricBatch]) -> list[MetricBatchView]:
    views: list[MetricBatchView] = []
    for item in items:
        views.append(to_metric_batch_view(item))
    return views


def sum_metric_batch_view(view: MetricBatchView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_window_days = int(view.window_days)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_quantity) + float(parsed_window_days) + parsed_null_ratio


def metric_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_metric_batch_code(code: str) -> str:
    """Puts a metric batch code in its canonical MB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MB-"):
        return clean
    return f"MB-{clean.replace(' ', '-')}"
