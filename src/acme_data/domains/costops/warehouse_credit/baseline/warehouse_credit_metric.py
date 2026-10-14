"""Warehouse credit metrics: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WarehouseCreditMetricStatus(StrEnum):
    """Where a warehouse credit metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WarehouseCreditMetric:
    """A warehouse credit metric. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    amount: float
    minimum: float
    country: str
    margin: float
    approved: bool
    status: WarehouseCreditMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditMetricStatus) -> bool:
        match self.status:
            case WarehouseCreditMetricStatus.CREATED:
                match next_:
                    case WarehouseCreditMetricStatus.PUBLISHED | WarehouseCreditMetricStatus.RETIRED:
                        return True
                return False
            case WarehouseCreditMetricStatus.VALIDATED:
                return next_ == WarehouseCreditMetricStatus.RETIRED
            case WarehouseCreditMetricStatus.PUBLISHED:
                match next_:
                    case WarehouseCreditMetricStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(self.budget * self.amount, 2)

    def copy(self) -> WarehouseCreditMetric:
        return WarehouseCreditMetric(
            code=self.code,
            name=self.name,
            budget=self.budget,
            amount=self.amount,
            minimum=self.minimum,
            country=self.country,
            margin=self.margin,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_warehouse_credit_metric(code: str, name: str) -> WarehouseCreditMetric:
    """Starts a warehouse credit metric in status created."""
    return WarehouseCreditMetric(
        code=code,
        name=name,
        budget=0.0,
        amount=0.0,
        minimum=0.0,
        country="",
        margin=0.0,
        approved=False,
        status=WarehouseCreditMetricStatus.CREATED,
    )


class WarehouseCreditMetricStore(Protocol):
    """Keeps warehouse credit metrics by code."""

    def find(self, code: str) -> WarehouseCreditMetric | None: ...

    def save(self, item: WarehouseCreditMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditMetric]: ...


@dataclass
class MemoryWarehouseCreditMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditMetric]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditMetric) -> None:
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

    def list(self) -> list[WarehouseCreditMetric]:
        out: list[WarehouseCreditMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_metric_store() -> WarehouseCreditMetricStore:
    return MemoryWarehouseCreditMetricStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditMetricStore
    entries: dict[str, WarehouseCreditMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditMetric]:
        return self.inner.list()


def new_cached_warehouse_credit_metric_store(
    inner: MemoryWarehouseCreditMetricStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditMetricStore:
    return CachedWarehouseCreditMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditMetricQuery:
    """Selects warehouse credit metrics. Empty fields match all."""

    country: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditMetric]) -> list[WarehouseCreditMetric]:
        matched: list[WarehouseCreditMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_metrics(
    store: WarehouseCreditMetricStore,
    query: WarehouseCreditMetricQuery,
) -> list[WarehouseCreditMetric]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditMetricView:
    """How screens and exports show a warehouse credit metric."""

    code: str
    name: str
    budget_text: str
    amount: str
    minimum_text: str
    country: str
    margin_text: str
    approved: str
    status_label: str


def to_warehouse_credit_metric_view(item: WarehouseCreditMetric) -> WarehouseCreditMetricView:
    return WarehouseCreditMetricView(
        code=truncate(item.code, 120),
        name=item.name,
        budget_text=format(item.budget, ".2f"),
        amount=format(item.amount, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        country=truncate(item.country, 120),
        margin_text=format(item.margin, ".2f"),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_metric_views(items: list[WarehouseCreditMetric]) -> list[WarehouseCreditMetricView]:
    views: list[WarehouseCreditMetricView] = []
    for item in items:
        views.append(to_warehouse_credit_metric_view(item))
    return views


def sum_warehouse_credit_metric_view(view: WarehouseCreditMetricView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_amount = float(view.amount)
    parsed_minimum = float(view.minimum_text)
    return parsed_budget + parsed_amount + parsed_minimum


def merge_warehouse_credit_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_warehouse_credit_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def warehouse_credit_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def warehouse_credit_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
