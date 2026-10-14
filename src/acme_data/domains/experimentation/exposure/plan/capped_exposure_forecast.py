"""Capped exposure forecasts: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedExposureForecastStatus(StrEnum):
    """Where a capped exposure forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedExposureForecast:
    """A capped exposure forecast. Its code is unique within a tenant."""

    code: str
    title: str
    created_at: int
    summary: str
    weight: float
    status: CappedExposureForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExposureForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedExposureForecastStatus) -> bool:
        match self.status:
            case CappedExposureForecastStatus.PROPOSED:
                return next_ == CappedExposureForecastStatus.REJECTED or next_ == CappedExposureForecastStatus.WITHDRAWN
            case CappedExposureForecastStatus.APPROVED:
                match next_:
                    case CappedExposureForecastStatus.REJECTED | CappedExposureForecastStatus.WITHDRAWN:
                        return True
                return False
            case CappedExposureForecastStatus.REJECTED:
                match next_:
                    case CappedExposureForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedExposureForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped exposure forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.created_at) - self.weight, 2)

    def copy(self) -> CappedExposureForecast:
        return CappedExposureForecast(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            summary=self.summary,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_exposure_forecast(code: str, title: str) -> CappedExposureForecast:
    """Starts a capped exposure forecast in status proposed."""
    return CappedExposureForecast(
        code=code,
        title=title,
        created_at=0,
        summary="",
        weight=0.0,
        status=CappedExposureForecastStatus.PROPOSED,
    )


class CappedExposureForecastStore(Protocol):
    """Keeps capped exposure forecasts by code."""

    def find(self, code: str) -> CappedExposureForecast | None: ...

    def save(self, item: CappedExposureForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExposureForecast]: ...


@dataclass
class MemoryCappedExposureForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExposureForecast]
    order: list[str]

    def find(self, code: str) -> CappedExposureForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExposureForecast) -> None:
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

    def list(self) -> list[CappedExposureForecast]:
        out: list[CappedExposureForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_exposure_forecast_store() -> CappedExposureForecastStore:
    return MemoryCappedExposureForecastStore(items={}, order=[])


@dataclass
class CachedCappedExposureForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExposureForecastStore
    entries: dict[str, CappedExposureForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExposureForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExposureForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExposureForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExposureForecast]:
        return self.inner.list()


def new_cached_capped_exposure_forecast_store(
    inner: MemoryCappedExposureForecastStore,
    ttl: int,
    clock: Clock,
) -> CappedExposureForecastStore:
    return CachedCappedExposureForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExposureForecastQuery:
    """Selects capped exposure forecasts. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExposureForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExposureForecast]) -> list[CappedExposureForecast]:
        matched: list[CappedExposureForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_exposure_forecasts(
    store: CappedExposureForecastStore,
    query: CappedExposureForecastQuery,
) -> list[CappedExposureForecast]:
    return query.apply(store.list())


def capped_exposure_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_capped_exposure_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-exposure-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
