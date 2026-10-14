"""Weighted mapping metrics: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class WeightedMappingMetricStatus(StrEnum):
    """Where a weighted mapping metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedMappingMetric:
    """The record of a weighted mapping metric and its current status."""

    code: str
    title: str
    minimum: float
    unit: str
    version: int
    archived: bool
    name: str
    model_id: str
    rate: float
    status: WeightedMappingMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMappingMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedMappingMetricStatus) -> bool:
        match self.status:
            case WeightedMappingMetricStatus.PLANNED:
                match next_:
                    case WeightedMappingMetricStatus.IN_PROGRESS | WeightedMappingMetricStatus.CANCELLED:
                        return True
                return False
            case WeightedMappingMetricStatus.SCHEDULED:
                return next_ == WeightedMappingMetricStatus.IN_PROGRESS or next_ == WeightedMappingMetricStatus.CANCELLED
            case WeightedMappingMetricStatus.IN_PROGRESS:
                match next_:
                    case WeightedMappingMetricStatus.COMPLETED:
                        return True
                return False
            case WeightedMappingMetricStatus.COMPLETED:
                return next_ == WeightedMappingMetricStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedMappingMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted mapping metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.rate * self.minimum, 2)

    def copy(self) -> WeightedMappingMetric:
        return WeightedMappingMetric(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            unit=self.unit,
            version=self.version,
            archived=self.archived,
            name=self.name,
            model_id=self.model_id,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_mapping_metric(code: str, title: str) -> WeightedMappingMetric:
    """Starts a weighted mapping metric in status planned."""
    return WeightedMappingMetric(
        code=code,
        title=title,
        minimum=0.0,
        unit="",
        version=0,
        archived=False,
        name="",
        model_id="",
        rate=0.0,
        status=WeightedMappingMetricStatus.PLANNED,
    )


class WeightedMappingMetricStore(Protocol):
    """Keeps weighted mapping metrics by code."""

    def find(self, code: str) -> WeightedMappingMetric | None: ...

    def save(self, item: WeightedMappingMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMappingMetric]: ...


@dataclass
class MemoryWeightedMappingMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMappingMetric]
    order: list[str]

    def find(self, code: str) -> WeightedMappingMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMappingMetric) -> None:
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

    def list(self) -> list[WeightedMappingMetric]:
        out: list[WeightedMappingMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_mapping_metric_store() -> WeightedMappingMetricStore:
    return MemoryWeightedMappingMetricStore(items={}, order=[])


@dataclass
class CachedWeightedMappingMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMappingMetricStore
    entries: dict[str, WeightedMappingMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMappingMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMappingMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMappingMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMappingMetric]:
        return self.inner.list()


def new_cached_weighted_mapping_metric_store(
    inner: MemoryWeightedMappingMetricStore,
    ttl: int,
    clock: Clock,
) -> WeightedMappingMetricStore:
    return CachedWeightedMappingMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMappingMetricQuery:
    """Selects weighted mapping metrics. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMappingMetric) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMappingMetric]) -> list[WeightedMappingMetric]:
        matched: list[WeightedMappingMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_mapping_metrics(
    store: WeightedMappingMetricStore,
    query: WeightedMappingMetricQuery,
) -> list[WeightedMappingMetric]:
    return query.apply(store.list())


def weighted_mapping_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45708.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45708.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_mapping_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_weighted_mapping_metric(score: float) -> str:
    """Names the band a weighted mapping metric score falls in."""
    if score < 22.1:
        return "elevated"
    if score < 27.4:
        return "ok"
    if score < 35.9:
        return "watch"
    if score < 92.7:
        return "high"
    return "medium"
