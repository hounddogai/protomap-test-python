"""Legacy domain forecasts: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LegacyDomainForecastStatus(StrEnum):
    """Where a legacy domain forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyDomainForecast:
    """A legacy domain forecast as the domain team keeps it."""

    code: str
    title: str
    country: str
    retries: int
    created_at: int
    schema_version: int
    notes: str
    owner_team: str
    visible: bool
    attempts: int
    status: LegacyDomainForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDomainForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyDomainForecastStatus) -> bool:
        match self.status:
            case LegacyDomainForecastStatus.NEW:
                match next_:
                    case LegacyDomainForecastStatus.DONE:
                        return True
                return False
            case LegacyDomainForecastStatus.QUEUED:
                return next_ == LegacyDomainForecastStatus.RUNNING or next_ == LegacyDomainForecastStatus.DONE
            case LegacyDomainForecastStatus.RUNNING:
                match next_:
                    case LegacyDomainForecastStatus.DONE | LegacyDomainForecastStatus.FAILED:
                        return True
                return False
            case LegacyDomainForecastStatus.DONE:
                return next_ == LegacyDomainForecastStatus.FAILED
        return False

    def move_to(self, next_: LegacyDomainForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy domain forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_load(self) -> float:
        return round(float(self.attempts) * float(self.created_at), 2)

    def copy(self) -> LegacyDomainForecast:
        return LegacyDomainForecast(
            code=self.code,
            title=self.title,
            country=self.country,
            retries=self.retries,
            created_at=self.created_at,
            schema_version=self.schema_version,
            notes=self.notes,
            owner_team=self.owner_team,
            visible=self.visible,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_domain_forecast(code: str, title: str) -> LegacyDomainForecast:
    """Starts a legacy domain forecast in status new."""
    return LegacyDomainForecast(
        code=code,
        title=title,
        country="",
        retries=0,
        created_at=0,
        schema_version=0,
        notes="",
        owner_team="",
        visible=False,
        attempts=0,
        status=LegacyDomainForecastStatus.NEW,
    )


class LegacyDomainForecastStore(Protocol):
    """Keeps legacy domain forecasts by code."""

    def find(self, code: str) -> LegacyDomainForecast | None: ...

    def save(self, item: LegacyDomainForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDomainForecast]: ...


@dataclass
class MemoryLegacyDomainForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDomainForecast]
    order: list[str]

    def find(self, code: str) -> LegacyDomainForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDomainForecast) -> None:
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

    def list(self) -> list[LegacyDomainForecast]:
        out: list[LegacyDomainForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_domain_forecast_store() -> LegacyDomainForecastStore:
    return MemoryLegacyDomainForecastStore(items={}, order=[])


@dataclass
class CachedLegacyDomainForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDomainForecastStore
    entries: dict[str, LegacyDomainForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDomainForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDomainForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDomainForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDomainForecast]:
        return self.inner.list()


def new_cached_legacy_domain_forecast_store(
    inner: MemoryLegacyDomainForecastStore,
    ttl: int,
    clock: Clock,
) -> LegacyDomainForecastStore:
    return CachedLegacyDomainForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDomainForecastQuery:
    """Selects legacy domain forecasts. Empty fields match all."""

    country: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDomainForecast) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDomainForecast]) -> list[LegacyDomainForecast]:
        matched: list[LegacyDomainForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_domain_forecasts(
    store: LegacyDomainForecastStore,
    query: LegacyDomainForecastQuery,
) -> list[LegacyDomainForecast]:
    return query.apply(store.list())


@dataclass
class LegacyDomainForecastView:
    """How screens and exports show a legacy domain forecast."""

    code: str
    title: str
    country: str
    retries: str
    created_at: str
    schema_version_text: str
    notes: str
    owner_team_text: str
    visible: str
    attempts: str
    status_label: str


def to_legacy_domain_forecast_view(item: LegacyDomainForecast) -> LegacyDomainForecastView:
    return LegacyDomainForecastView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 40),
        country=item.country,
        retries=str(item.retries),
        created_at=str(item.created_at),
        schema_version_text=str(item.schema_version),
        notes=truncate(item.notes, 64),
        owner_team_text=item.owner_team,
        visible=f"{item.visible}",
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_domain_forecast_views(items: list[LegacyDomainForecast]) -> list[LegacyDomainForecastView]:
    views: list[LegacyDomainForecastView] = []
    for item in items:
        views.append(to_legacy_domain_forecast_view(item))
    return views


def sum_legacy_domain_forecast_view(view: LegacyDomainForecastView) -> float:
    parsed_retries = int(view.retries)
    parsed_created_at = int(view.created_at)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_retries) + float(parsed_created_at) + float(parsed_schema_version)


def legacy_domain_forecast_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_legacy_domain_forecast(score: float) -> str:
    """Names the band a legacy domain forecast score falls in."""
    if score < 17.5:
        return "ok"
    if score < 56.3:
        return "watch"
    if score < 75.3:
        return "high"
    return "elevated"


def legacy_domain_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def legacy_domain_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
