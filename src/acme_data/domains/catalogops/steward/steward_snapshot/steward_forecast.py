"""Steward forecasts: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.mapping.certification_mapping import classify_certification_mapping
from acme_data.domains.catalogops.certification.mapping.rolling_certification_manifest import (
    RollingCertificationManifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardForecastStatus(StrEnum):
    """Where a steward forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StewardForecast:
    """A steward forecast. Its code is unique within a tenant."""

    code: str
    title: str
    attributes: dict[str, str]
    category: str
    row_count: int
    created_at: int
    window_days: int
    visible: bool
    drift: float
    contact_email: str
    status: StewardForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StewardForecastStatus) -> bool:
        match self.status:
            case StewardForecastStatus.PLANNED:
                return next_ == StewardForecastStatus.COMPLETED
            case StewardForecastStatus.SCHEDULED:
                return next_ == StewardForecastStatus.COMPLETED
            case StewardForecastStatus.IN_PROGRESS:
                match next_:
                    case StewardForecastStatus.CANCELLED:
                        return True
                return False
            case StewardForecastStatus.COMPLETED:
                return next_ == StewardForecastStatus.CANCELLED
        return False

    def move_to(self, next_: StewardForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'steward forecast'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.row_count) + self.drift, 2)

    def copy(self) -> StewardForecast:
        return StewardForecast(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            category=self.category,
            row_count=self.row_count,
            created_at=self.created_at,
            window_days=self.window_days,
            visible=self.visible,
            drift=self.drift,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_steward_forecast(code: str, title: str) -> StewardForecast:
    """Starts a steward forecast in status planned."""
    return StewardForecast(
        code=code,
        title=title,
        attributes={},
        category="",
        row_count=0,
        created_at=0,
        window_days=0,
        visible=False,
        drift=0.0,
        contact_email="",
        status=StewardForecastStatus.PLANNED,
    )


class StewardForecastStore(Protocol):
    """Keeps steward forecasts by code."""

    def find(self, code: str) -> StewardForecast | None: ...

    def save(self, item: StewardForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardForecast]: ...


@dataclass
class MemoryStewardForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardForecast]
    order: list[str]

    def find(self, code: str) -> StewardForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardForecast) -> None:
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

    def list(self) -> list[StewardForecast]:
        out: list[StewardForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_forecast_store() -> StewardForecastStore:
    return MemoryStewardForecastStore(items={}, order=[])


@dataclass
class CachedStewardForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardForecastStore
    entries: dict[str, StewardForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardForecast]:
        return self.inner.list()


def new_cached_steward_forecast_store(
    inner: MemoryStewardForecastStore,
    ttl: int,
    clock: Clock,
) -> StewardForecastStore:
    return CachedStewardForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardForecastQuery:
    """Selects steward forecasts. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardForecast) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardForecast]) -> list[StewardForecast]:
        matched: list[StewardForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_forecasts(store: StewardForecastStore, query: StewardForecastQuery) -> list[StewardForecast]:
    return query.apply(store.list())


@dataclass
class StewardForecastReport:
    """Totals of steward forecasts by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_steward_forecast_report(title: str, items: list[StewardForecast], clock: Clock) -> StewardForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return StewardForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def steward_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def steward_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48724.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48724.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_steward_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def steward_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_rolling_certification_manifests_for_forecast(
    items: list[RollingCertificationManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_steward_forecasts_from_manifest(items: list[RollingCertificationManifest]) -> list[StewardForecast]:
    out: list[StewardForecast] = []
    for item in items:
        derived = new_steward_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_steward_forecast(item: StewardForecast) -> str:
    return classify_certification_mapping(item.net_total())
