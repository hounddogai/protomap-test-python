"""Connector variances: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ConnectorVarianceStatus(StrEnum):
    """Where a connector variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConnectorVariance:
    """The record of a connector variance and its current status."""

    code: str
    label: str
    null_ratio: float
    weight: float
    visible: bool
    notes: str
    partition: str
    locale: str
    priority: int
    status: ConnectorVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConnectorVarianceStatus) -> bool:
        match self.status:
            case ConnectorVarianceStatus.PLANNED:
                match next_:
                    case ConnectorVarianceStatus.IN_PROGRESS | ConnectorVarianceStatus.COMPLETED:
                        return True
                return False
            case ConnectorVarianceStatus.SCHEDULED:
                return next_ == ConnectorVarianceStatus.COMPLETED or next_ == ConnectorVarianceStatus.CANCELLED
            case ConnectorVarianceStatus.IN_PROGRESS:
                match next_:
                    case ConnectorVarianceStatus.CANCELLED:
                        return True
                return False
            case ConnectorVarianceStatus.COMPLETED:
                return next_ == ConnectorVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: ConnectorVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'connector variance'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.weight + float(self.priority), 2)

    def copy(self) -> ConnectorVariance:
        return ConnectorVariance(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            weight=self.weight,
            visible=self.visible,
            notes=self.notes,
            partition=self.partition,
            locale=self.locale,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_connector_variance(code: str, label: str) -> ConnectorVariance:
    """Starts a connector variance in status planned."""
    return ConnectorVariance(
        code=code,
        label=label,
        null_ratio=0.0,
        weight=0.0,
        visible=False,
        notes="",
        partition="",
        locale="",
        priority=0,
        status=ConnectorVarianceStatus.PLANNED,
    )


class ConnectorVarianceStore(Protocol):
    """Keeps connector variances by code."""

    def find(self, code: str) -> ConnectorVariance | None: ...

    def save(self, item: ConnectorVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorVariance]: ...


@dataclass
class MemoryConnectorVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorVariance]
    order: list[str]

    def find(self, code: str) -> ConnectorVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorVariance) -> None:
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

    def list(self) -> list[ConnectorVariance]:
        out: list[ConnectorVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_variance_store() -> ConnectorVarianceStore:
    return MemoryConnectorVarianceStore(items={}, order=[])


@dataclass
class CachedConnectorVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorVarianceStore
    entries: dict[str, ConnectorVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorVariance]:
        return self.inner.list()


def new_cached_connector_variance_store(
    inner: MemoryConnectorVarianceStore,
    ttl: int,
    clock: Clock,
) -> ConnectorVarianceStore:
    return CachedConnectorVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorVarianceQuery:
    """Selects connector variances. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorVariance]) -> list[ConnectorVariance]:
        matched: list[ConnectorVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_variances(
    store: ConnectorVarianceStore,
    query: ConnectorVarianceQuery,
) -> list[ConnectorVariance]:
    return query.apply(store.list())


def connector_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_connector_variance(score: float) -> str:
    """Names the band a connector variance score falls in."""
    if score < 18.7:
        return "medium"
    if score < 85.3:
        return "watch"
    if score < 92.8:
        return "ok"
    return "critical"


def merge_connector_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
