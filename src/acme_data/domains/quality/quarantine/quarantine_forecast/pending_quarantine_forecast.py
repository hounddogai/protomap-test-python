"""Pending quarantine forecasts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class PendingQuarantineForecastStatus(StrEnum):
    """Where a pending quarantine forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingQuarantineForecast:
    """The record of a pending quarantine forecast and its current status."""

    code: str
    title: str
    reviewer: str
    unit: str
    limit: int
    job_id: str
    status: PendingQuarantineForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQuarantineForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingQuarantineForecastStatus) -> bool:
        match self.status:
            case PendingQuarantineForecastStatus.DRAFT:
                match next_:
                    case PendingQuarantineForecastStatus.CLOSED:
                        return True
                return False
            case PendingQuarantineForecastStatus.PENDING:
                return next_ == PendingQuarantineForecastStatus.SUSPENDED or next_ == PendingQuarantineForecastStatus.CLOSED
            case PendingQuarantineForecastStatus.ACTIVE:
                match next_:
                    case PendingQuarantineForecastStatus.SUSPENDED | PendingQuarantineForecastStatus.CLOSED:
                        return True
                return False
            case PendingQuarantineForecastStatus.SUSPENDED:
                match next_:
                    case PendingQuarantineForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQuarantineForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending quarantine forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> PendingQuarantineForecast:
        return PendingQuarantineForecast(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            unit=self.unit,
            limit=self.limit,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_quarantine_forecast(code: str, title: str) -> PendingQuarantineForecast:
    """Starts a pending quarantine forecast in status draft."""
    return PendingQuarantineForecast(
        code=code,
        title=title,
        reviewer="",
        unit="",
        limit=0,
        job_id="",
        status=PendingQuarantineForecastStatus.DRAFT,
    )


class PendingQuarantineForecastStore(Protocol):
    """Keeps pending quarantine forecasts by code."""

    def find(self, code: str) -> PendingQuarantineForecast | None: ...

    def save(self, item: PendingQuarantineForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQuarantineForecast]: ...


@dataclass
class MemoryPendingQuarantineForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQuarantineForecast]
    order: list[str]

    def find(self, code: str) -> PendingQuarantineForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQuarantineForecast) -> None:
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

    def list(self) -> list[PendingQuarantineForecast]:
        out: list[PendingQuarantineForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_quarantine_forecast_store() -> PendingQuarantineForecastStore:
    return MemoryPendingQuarantineForecastStore(items={}, order=[])


@dataclass
class CachedPendingQuarantineForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQuarantineForecastStore
    entries: dict[str, PendingQuarantineForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQuarantineForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQuarantineForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQuarantineForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQuarantineForecast]:
        return self.inner.list()


def new_cached_pending_quarantine_forecast_store(
    inner: MemoryPendingQuarantineForecastStore,
    ttl: int,
    clock: Clock,
) -> PendingQuarantineForecastStore:
    return CachedPendingQuarantineForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQuarantineForecastQuery:
    """Selects pending quarantine forecasts. Empty fields match all."""

    unit: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQuarantineForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQuarantineForecast]) -> list[PendingQuarantineForecast]:
        matched: list[PendingQuarantineForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_quarantine_forecasts(
    store: PendingQuarantineForecastStore,
    query: PendingQuarantineForecastQuery,
) -> list[PendingQuarantineForecast]:
    return query.apply(store.list())


class PendingQuarantineForecastFactor(Protocol):
    """One step of the pending quarantine forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQuarantineForecast, value: float) -> float: ...


@dataclass
class PendingQuarantineForecastLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: PendingQuarantineForecast, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentPendingQuarantineForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingQuarantineForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPendingQuarantineForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingQuarantineForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingQuarantineForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQuarantineForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingQuarantineForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingQuarantineForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitPendingQuarantineForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PendingQuarantineForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingQuarantineForecastEngine:
    """Runs the pending quarantine forecast steps in order and keeps a trace of each."""

    steps: list[PendingQuarantineForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingQuarantineForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingQuarantineForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_quarantine_forecast_engine(flags: Registry) -> PendingQuarantineForecastEngine:
    return PendingQuarantineForecastEngine(
        steps=[PendingQuarantineForecastLimitOffsetAdjuster(weight=0.48), PercentPendingQuarantineForecastAdjuster(percent=14.9), FlaggedPendingQuarantineForecastAdjuster(flags=flags, flag="pending-quarantine-forecast-capped", percent=-7.8), MinimumPendingQuarantineForecastAdjuster(minimum=35.8), TieredPendingQuarantineForecastAdjuster(bounds=[335.0, 1382.0, 6126.0, 9502.0], rates=[1.18, 0.87, 1.15, 1.06]), UnitPendingQuarantineForecastAdjuster(factors={"south": 1.09, "east": 1.13})],
        trace=[],
        floor=3.0,
        ceiling=69365.7,
    )


@dataclass
class PendingQuarantineForecastView:
    """How screens and exports show a pending quarantine forecast."""

    code: str
    title: str
    reviewer: str
    unit: str
    limit_text: str
    job_id_text: str
    status_label: str


def to_pending_quarantine_forecast_view(item: PendingQuarantineForecast) -> PendingQuarantineForecastView:
    return PendingQuarantineForecastView(
        code=truncate(item.code, 40),
        title=item.title,
        reviewer=item.reviewer,
        unit=item.unit,
        limit_text=str(item.limit),
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_pending_quarantine_forecast_views(
    items: list[PendingQuarantineForecast],
) -> list[PendingQuarantineForecastView]:
    views: list[PendingQuarantineForecastView] = []
    for item in items:
        views.append(to_pending_quarantine_forecast_view(item))
    return views


def sum_pending_quarantine_forecast_view(view: PendingQuarantineForecastView) -> float:
    parsed_limit = int(view.limit_text)
    return float(parsed_limit)


def pending_quarantine_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_quarantine_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_quarantine_forecast(score: float) -> str:
    """Names the band a pending quarantine forecast score falls in."""
    if score < 15.4:
        return "medium"
    if score < 26.1:
        return "high"
    if score < 68.5:
        return "elevated"
    return "watch"


def pending_quarantine_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38283.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38283.0:
            break
        spent += amount
        accepted += 1
    return accepted
