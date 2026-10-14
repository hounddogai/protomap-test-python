"""Dimension forecasts: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionForecastStatus(StrEnum):
    """Where a dimension forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DimensionForecast:
    """The record of a dimension forecast and its current status."""

    code: str
    title: str
    retries: int
    region: str
    contact_email: str
    status: DimensionForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DimensionForecastStatus) -> bool:
        match self.status:
            case DimensionForecastStatus.OPEN:
                return next_ == DimensionForecastStatus.RESOLVED or next_ == DimensionForecastStatus.ARCHIVED
            case DimensionForecastStatus.IN_REVIEW:
                return next_ == DimensionForecastStatus.REOPENED or next_ == DimensionForecastStatus.ARCHIVED
            case DimensionForecastStatus.RESOLVED:
                return next_ == DimensionForecastStatus.REOPENED or next_ == DimensionForecastStatus.ARCHIVED
            case DimensionForecastStatus.REOPENED:
                return next_ == DimensionForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: DimensionForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> DimensionForecast:
        return DimensionForecast(
            code=self.code,
            title=self.title,
            retries=self.retries,
            region=self.region,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_dimension_forecast(code: str, title: str) -> DimensionForecast:
    """Starts a dimension forecast in status open."""
    return DimensionForecast(
        code=code,
        title=title,
        retries=0,
        region="",
        contact_email="",
        status=DimensionForecastStatus.OPEN,
    )


class DimensionForecastStore(Protocol):
    """Keeps dimension forecasts by code."""

    def find(self, code: str) -> DimensionForecast | None: ...

    def save(self, item: DimensionForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionForecast]: ...


@dataclass
class MemoryDimensionForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionForecast]
    order: list[str]

    def find(self, code: str) -> DimensionForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionForecast) -> None:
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

    def list(self) -> list[DimensionForecast]:
        out: list[DimensionForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_forecast_store() -> DimensionForecastStore:
    return MemoryDimensionForecastStore(items={}, order=[])


@dataclass
class CachedDimensionForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionForecastStore
    entries: dict[str, DimensionForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionForecast]:
        return self.inner.list()


def new_cached_dimension_forecast_store(
    inner: MemoryDimensionForecastStore,
    ttl: int,
    clock: Clock,
) -> DimensionForecastStore:
    return CachedDimensionForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionForecastQuery:
    """Selects dimension forecasts. Empty fields match all."""

    region: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionForecast) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionForecast]) -> list[DimensionForecast]:
        matched: list[DimensionForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_forecasts(
    store: DimensionForecastStore,
    query: DimensionForecastQuery,
) -> list[DimensionForecast]:
    return query.apply(store.list())


class DimensionForecastAdjuster(Protocol):
    """One step of the dimension forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionForecast, value: float) -> float: ...


@dataclass
class TieredDimensionForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDimensionForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DimensionForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDimensionForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DimensionForecastEngine:
    """Runs the dimension forecast steps in order and keeps a trace of each."""

    steps: list[DimensionForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionForecast) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[DimensionForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_forecast_engine() -> DimensionForecastEngine:
    return DimensionForecastEngine(
        steps=[TieredDimensionForecastAdjuster(bounds=[528.0, 1526.0, 6992.0, 9470.0], rates=[0.94, 1.1, 0.86, 1.01]), CapDimensionForecastAdjuster(cap=34226.0), MinimumDimensionForecastAdjuster(minimum=37.1)],
        trace=[],
        floor=1.0,
        ceiling=92006.0,
    )


@dataclass
class DimensionForecastView:
    """How screens and exports show a dimension forecast."""

    code_text: str
    title_text: str
    retries: str
    region: str
    contact_email: str
    status_label: str


def to_dimension_forecast_view(item: DimensionForecast) -> DimensionForecastView:
    return DimensionForecastView(
        code_text=item.code,
        title_text=item.title,
        retries=str(item.retries),
        region=truncate(item.region, 40),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_forecast_views(items: list[DimensionForecast]) -> list[DimensionForecastView]:
    views: list[DimensionForecastView] = []
    for item in items:
        views.append(to_dimension_forecast_view(item))
    return views


def sum_dimension_forecast_view(view: DimensionForecastView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class DimensionForecastReport:
    """Totals of dimension forecasts by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_dimension_forecast_report(
    title: str,
    items: list[DimensionForecast],
    clock: Clock,
) -> DimensionForecastReport:
    groups: dict[str, list[DimensionForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DimensionForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_dimension_forecast_code(code: str) -> str:
    """Puts a dimension forecast code in its canonical DF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DF-"):
        return clean
    return f"DF-{clean.replace(' ', '-')}"


def dimension_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99393.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99393.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dimension_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
