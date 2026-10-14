"""Analysis forecasts: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisForecastStatus(StrEnum):
    """Where a analysis forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AnalysisForecast:
    """One analysis forecast, with what the planners need to act on it."""

    code: str
    label: str
    attributes: dict[str, str]
    owner_id: str
    phone: str
    floor_value: float
    visible: bool
    amount: float
    active: bool
    limit: int
    quantity: int
    status: AnalysisForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AnalysisForecastStatus) -> bool:
        match self.status:
            case AnalysisForecastStatus.OPEN:
                return next_ == AnalysisForecastStatus.REOPENED
            case AnalysisForecastStatus.IN_REVIEW:
                match next_:
                    case AnalysisForecastStatus.RESOLVED | AnalysisForecastStatus.ARCHIVED:
                        return True
                return False
            case AnalysisForecastStatus.RESOLVED:
                return next_ == AnalysisForecastStatus.ARCHIVED
            case AnalysisForecastStatus.REOPENED:
                return next_ == AnalysisForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: AnalysisForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'analysis forecast'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(float(self.quantity) + self.amount, 2)

    def copy(self) -> AnalysisForecast:
        return AnalysisForecast(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            owner_id=self.owner_id,
            phone=self.phone,
            floor_value=self.floor_value,
            visible=self.visible,
            amount=self.amount,
            active=self.active,
            limit=self.limit,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_analysis_forecast(code: str, label: str) -> AnalysisForecast:
    """Starts a analysis forecast in status open."""
    return AnalysisForecast(
        code=code,
        label=label,
        attributes={},
        owner_id="",
        phone="",
        floor_value=0.0,
        visible=False,
        amount=0.0,
        active=False,
        limit=0,
        quantity=0,
        status=AnalysisForecastStatus.OPEN,
    )


class AnalysisForecastStore(Protocol):
    """Keeps analysis forecasts by code."""

    def find(self, code: str) -> AnalysisForecast | None: ...

    def save(self, item: AnalysisForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisForecast]: ...


@dataclass
class MemoryAnalysisForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisForecast]
    order: list[str]

    def find(self, code: str) -> AnalysisForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisForecast) -> None:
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

    def list(self) -> list[AnalysisForecast]:
        out: list[AnalysisForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_forecast_store() -> AnalysisForecastStore:
    return MemoryAnalysisForecastStore(items={}, order=[])


@dataclass
class CachedAnalysisForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisForecastStore
    entries: dict[str, AnalysisForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisForecast]:
        return self.inner.list()


def new_cached_analysis_forecast_store(
    inner: MemoryAnalysisForecastStore,
    ttl: int,
    clock: Clock,
) -> AnalysisForecastStore:
    return CachedAnalysisForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisForecastQuery:
    """Selects analysis forecasts. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisForecast]) -> list[AnalysisForecast]:
        matched: list[AnalysisForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_forecasts(store: AnalysisForecastStore, query: AnalysisForecastQuery) -> list[AnalysisForecast]:
    return query.apply(store.list())


class AnalysisForecastFactor(Protocol):
    """One step of the analysis forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisForecast, value: float) -> float: ...


@dataclass
class AnalysisForecastLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: AnalysisForecast, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class PercentAnalysisForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAnalysisForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAnalysisForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAnalysisForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAnalysisForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AnalysisForecastEngine:
    """Runs the analysis forecast steps in order and keeps a trace of each."""

    steps: list[AnalysisForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AnalysisForecast) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_analysis_forecast_engine(flags: Registry) -> AnalysisForecastEngine:
    return AnalysisForecastEngine(
        steps=[AnalysisForecastLimitOffsetAdjuster(weight=1.53), PercentAnalysisForecastAdjuster(percent=-7.7), CapAnalysisForecastAdjuster(cap=37521.0), TieredAnalysisForecastAdjuster(bounds=[2094.0, 3277.0, 4515.0, 5126.0], rates=[1.05, 1.04, 0.85, 0.93]), FlaggedAnalysisForecastAdjuster(flags=flags, flag="analysis-forecast-lenient", percent=-8.7), MinimumAnalysisForecastAdjuster(minimum=17.1)],
        trace=[],
        floor=1.9,
        ceiling=33567.7,
    )


@dataclass
class AnalysisForecastReport:
    """Totals of analysis forecasts by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_analysis_forecast_report(
    title: str,
    items: list[AnalysisForecast],
    clock: Clock,
) -> AnalysisForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def analysis_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33444.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33444.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_analysis_forecast(score: float) -> str:
    """Names the band a analysis forecast score falls in."""
    if score < 48.3:
        return "critical"
    if score < 83.1:
        return "medium"
    return "minimal"
