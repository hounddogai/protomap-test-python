"""View forecasts: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ViewForecastStatus(StrEnum):
    """Where a view forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ViewForecast:
    """A view forecast. Its code is unique within a tenant."""

    code: str
    title: str
    updated_at: int
    summary: str
    external_ref: str
    status: ViewForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ViewForecastStatus) -> bool:
        match self.status:
            case ViewForecastStatus.PROPOSED:
                return next_ == ViewForecastStatus.APPROVED or next_ == ViewForecastStatus.REJECTED
            case ViewForecastStatus.APPROVED:
                match next_:
                    case ViewForecastStatus.REJECTED | ViewForecastStatus.WITHDRAWN:
                        return True
                return False
            case ViewForecastStatus.REJECTED:
                return next_ == ViewForecastStatus.WITHDRAWN
        return False

    def move_to(self, next_: ViewForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> ViewForecast:
        return ViewForecast(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            summary=self.summary,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_view_forecast(code: str, title: str) -> ViewForecast:
    """Starts a view forecast in status proposed."""
    return ViewForecast(
        code=code,
        title=title,
        updated_at=0,
        summary="",
        external_ref="",
        status=ViewForecastStatus.PROPOSED,
    )


class ViewForecastStore(Protocol):
    """Keeps view forecasts by code."""

    def find(self, code: str) -> ViewForecast | None: ...

    def save(self, item: ViewForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewForecast]: ...


@dataclass
class MemoryViewForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewForecast]
    order: list[str]

    def find(self, code: str) -> ViewForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewForecast) -> None:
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

    def list(self) -> list[ViewForecast]:
        out: list[ViewForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_forecast_store() -> ViewForecastStore:
    return MemoryViewForecastStore(items={}, order=[])


@dataclass
class CachedViewForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewForecastStore
    entries: dict[str, ViewForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewForecast]:
        return self.inner.list()


def new_cached_view_forecast_store(inner: MemoryViewForecastStore, ttl: int, clock: Clock) -> ViewForecastStore:
    return CachedViewForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewForecastQuery:
    """Selects view forecasts. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewForecast]) -> list[ViewForecast]:
        matched: list[ViewForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_forecasts(store: ViewForecastStore, query: ViewForecastQuery) -> list[ViewForecast]:
    return query.apply(store.list())


def view_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def view_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def view_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23466.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23466.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_view_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
