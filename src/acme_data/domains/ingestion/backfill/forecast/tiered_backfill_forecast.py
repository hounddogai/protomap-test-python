"""Tiered backfill forecasts: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredBackfillForecastStatus(StrEnum):
    """Where a tiered backfill forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredBackfillForecast:
    """The record of a tiered backfill forecast and its current status."""

    code: str
    label: str
    capacity: int
    accuracy: float
    attributes: dict[str, str]
    bytes_scanned: int
    status: TieredBackfillForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBackfillForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredBackfillForecastStatus) -> bool:
        match self.status:
            case TieredBackfillForecastStatus.DRAFT:
                return next_ == TieredBackfillForecastStatus.ACTIVE
            case TieredBackfillForecastStatus.PENDING:
                match next_:
                    case TieredBackfillForecastStatus.ACTIVE | TieredBackfillForecastStatus.SUSPENDED:
                        return True
                return False
            case TieredBackfillForecastStatus.ACTIVE:
                match next_:
                    case TieredBackfillForecastStatus.SUSPENDED:
                        return True
                return False
            case TieredBackfillForecastStatus.SUSPENDED:
                return next_ == TieredBackfillForecastStatus.CLOSED
        return False

    def move_to(self, next_: TieredBackfillForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered backfill forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(float(self.capacity) + float(self.bytes_scanned), 2)

    def copy(self) -> TieredBackfillForecast:
        return TieredBackfillForecast(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            accuracy=self.accuracy,
            attributes=self.attributes,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_backfill_forecast(code: str, label: str) -> TieredBackfillForecast:
    """Starts a tiered backfill forecast in status draft."""
    return TieredBackfillForecast(
        code=code,
        label=label,
        capacity=0,
        accuracy=0.0,
        attributes={},
        bytes_scanned=0,
        status=TieredBackfillForecastStatus.DRAFT,
    )


class TieredBackfillForecastStore(Protocol):
    """Keeps tiered backfill forecasts by code."""

    def find(self, code: str) -> TieredBackfillForecast | None: ...

    def save(self, item: TieredBackfillForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBackfillForecast]: ...


@dataclass
class MemoryTieredBackfillForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBackfillForecast]
    order: list[str]

    def find(self, code: str) -> TieredBackfillForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBackfillForecast) -> None:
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

    def list(self) -> list[TieredBackfillForecast]:
        out: list[TieredBackfillForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_backfill_forecast_store() -> TieredBackfillForecastStore:
    return MemoryTieredBackfillForecastStore(items={}, order=[])


@dataclass
class CachedTieredBackfillForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBackfillForecastStore
    entries: dict[str, TieredBackfillForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBackfillForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBackfillForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBackfillForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBackfillForecast]:
        return self.inner.list()


def new_cached_tiered_backfill_forecast_store(
    inner: MemoryTieredBackfillForecastStore,
    ttl: int,
    clock: Clock,
) -> TieredBackfillForecastStore:
    return CachedTieredBackfillForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredBackfillForecastQuery:
    """Selects tiered backfill forecasts. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBackfillForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBackfillForecast]) -> list[TieredBackfillForecast]:
        matched: list[TieredBackfillForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_backfill_forecasts(
    store: TieredBackfillForecastStore,
    query: TieredBackfillForecastQuery,
) -> list[TieredBackfillForecast]:
    return query.apply(store.list())


@dataclass
class TieredBackfillForecastView:
    """How screens and exports show a tiered backfill forecast."""

    code: str
    label: str
    capacity_text: str
    accuracy: str
    bytes_scanned: str
    status_label: str


def to_tiered_backfill_forecast_view(item: TieredBackfillForecast) -> TieredBackfillForecastView:
    return TieredBackfillForecastView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 64),
        capacity_text=str(item.capacity),
        accuracy=format(item.accuracy, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_backfill_forecast_views(items: list[TieredBackfillForecast]) -> list[TieredBackfillForecastView]:
    views: list[TieredBackfillForecastView] = []
    for item in items:
        views.append(to_tiered_backfill_forecast_view(item))
    return views


def sum_tiered_backfill_forecast_view(view: TieredBackfillForecastView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_accuracy = float(view.accuracy)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_capacity) + parsed_accuracy + float(parsed_bytes_scanned)


def probe_tiered_backfill_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-backfill-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tiered_backfill_forecast_code(code: str) -> str:
    """Puts a tiered backfill forecast code in its canonical TBF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TBF-"):
        return clean
    return f"TBF-{clean.replace(' ', '-')}"
