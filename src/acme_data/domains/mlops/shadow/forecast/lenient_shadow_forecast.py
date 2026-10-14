"""Lenient shadow forecasts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class LenientShadowForecastStatus(StrEnum):
    """Where a lenient shadow forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientShadowForecast:
    """The record of a lenient shadow forecast and its current status."""

    code: str
    label: str
    discount: float
    starts_at: int
    checksum: str
    maximum: float
    grace_days: int
    attempts: int
    amount: float
    status: LenientShadowForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientShadowForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientShadowForecastStatus) -> bool:
        match self.status:
            case LenientShadowForecastStatus.REQUESTED:
                return next_ == LenientShadowForecastStatus.GRANTED or next_ == LenientShadowForecastStatus.REVOKED
            case LenientShadowForecastStatus.GRANTED:
                match next_:
                    case LenientShadowForecastStatus.REVOKED | LenientShadowForecastStatus.EXPIRED:
                        return True
                return False
            case LenientShadowForecastStatus.REVOKED:
                match next_:
                    case LenientShadowForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientShadowForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient shadow forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'lenient shadow forecast'} {self.code}"

    def projected_value(self) -> float:
        return round(self.amount * self.maximum, 2)

    def copy(self) -> LenientShadowForecast:
        return LenientShadowForecast(
            code=self.code,
            label=self.label,
            discount=self.discount,
            starts_at=self.starts_at,
            checksum=self.checksum,
            maximum=self.maximum,
            grace_days=self.grace_days,
            attempts=self.attempts,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_shadow_forecast(code: str, label: str) -> LenientShadowForecast:
    """Starts a lenient shadow forecast in status requested."""
    return LenientShadowForecast(
        code=code,
        label=label,
        discount=0.0,
        starts_at=0,
        checksum="",
        maximum=0.0,
        grace_days=0,
        attempts=0,
        amount=0.0,
        status=LenientShadowForecastStatus.REQUESTED,
    )


class LenientShadowForecastStore(Protocol):
    """Keeps lenient shadow forecasts by code."""

    def find(self, code: str) -> LenientShadowForecast | None: ...

    def save(self, item: LenientShadowForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientShadowForecast]: ...


@dataclass
class MemoryLenientShadowForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientShadowForecast]
    order: list[str]

    def find(self, code: str) -> LenientShadowForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientShadowForecast) -> None:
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

    def list(self) -> list[LenientShadowForecast]:
        out: list[LenientShadowForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_shadow_forecast_store() -> LenientShadowForecastStore:
    return MemoryLenientShadowForecastStore(items={}, order=[])


@dataclass
class CachedLenientShadowForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientShadowForecastStore
    entries: dict[str, LenientShadowForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientShadowForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientShadowForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientShadowForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientShadowForecast]:
        return self.inner.list()


def new_cached_lenient_shadow_forecast_store(
    inner: MemoryLenientShadowForecastStore,
    ttl: int,
    clock: Clock,
) -> LenientShadowForecastStore:
    return CachedLenientShadowForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientShadowForecastQuery:
    """Selects lenient shadow forecasts. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientShadowForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientShadowForecast]) -> list[LenientShadowForecast]:
        matched: list[LenientShadowForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_shadow_forecasts(
    store: LenientShadowForecastStore,
    query: LenientShadowForecastQuery,
) -> list[LenientShadowForecast]:
    return query.apply(store.list())


class LenientShadowForecastStep(Protocol):
    """One step of the lenient shadow forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientShadowForecast, value: float) -> float: ...


@dataclass
class MinimumLenientShadowForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientShadowForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientShadowForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientShadowForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLenientShadowForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientShadowForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientShadowForecastGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: LenientShadowForecast, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PercentLenientShadowForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientShadowForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientShadowForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientShadowForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientShadowForecastEngine:
    """Runs the lenient shadow forecast steps in order and keeps a trace of each."""

    steps: list[LenientShadowForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientShadowForecast) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientShadowForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_shadow_forecast_engine(flags: Registry) -> LenientShadowForecastEngine:
    return LenientShadowForecastEngine(
        steps=[MinimumLenientShadowForecastAdjuster(minimum=13.6), TieredLenientShadowForecastAdjuster(bounds=[3019.0, 3639.0], rates=[0.8, 0.94]), CapLenientShadowForecastAdjuster(cap=12825.0), LenientShadowForecastGraceDaysOffsetAdjuster(weight=1.73), PercentLenientShadowForecastAdjuster(percent=6.8), FlaggedLenientShadowForecastAdjuster(flags=flags, flag="lenient-shadow-forecast-strict", percent=6.8)],
        trace=[],
        floor=3.9,
        ceiling=85984.9,
    )


@dataclass
class LenientShadowForecastView:
    """How screens and exports show a lenient shadow forecast."""

    code: str
    label: str
    discount_text: str
    starts_at: str
    checksum: str
    maximum: str
    grace_days: str
    attempts_text: str
    amount_text: str
    status_label: str


def to_lenient_shadow_forecast_view(item: LenientShadowForecast) -> LenientShadowForecastView:
    return LenientShadowForecastView(
        code=truncate(item.code, 40),
        label=item.label,
        discount_text=format(item.discount, ".2f"),
        starts_at=str(item.starts_at),
        checksum=item.checksum,
        maximum=format(item.maximum, ".2f"),
        grace_days=str(item.grace_days),
        attempts_text=str(item.attempts),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_shadow_forecast_views(items: list[LenientShadowForecast]) -> list[LenientShadowForecastView]:
    views: list[LenientShadowForecastView] = []
    for item in items:
        views.append(to_lenient_shadow_forecast_view(item))
    return views


def sum_lenient_shadow_forecast_view(view: LenientShadowForecastView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_starts_at = int(view.starts_at)
    parsed_maximum = float(view.maximum)
    return parsed_discount + float(parsed_starts_at) + parsed_maximum


def classify_lenient_shadow_forecast(score: float) -> str:
    """Names the band a lenient shadow forecast score falls in."""
    if score < 18.7:
        return "ok"
    if score < 23.8:
        return "low"
    if score < 49.6:
        return "watch"
    if score < 76.7:
        return "elevated"
    return "critical"


def merge_lenient_shadow_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_shadow_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def lenient_shadow_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85578.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85578.0:
            break
        spent += amount
        accepted += 1
    return accepted
