"""Backfill forecasts: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BackfillForecastStatus(StrEnum):
    """Where a backfill forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BackfillForecast:
    """The record of a backfill forecast and its current status."""

    code: str
    label: str
    description: str
    notes: str
    sample_rate: float
    reviewer: str
    budget: float
    job_id: str
    segment: str
    status: BackfillForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BackfillForecastStatus) -> bool:
        match self.status:
            case BackfillForecastStatus.OPEN:
                return next_ == BackfillForecastStatus.IN_REVIEW
            case BackfillForecastStatus.IN_REVIEW:
                match next_:
                    case BackfillForecastStatus.RESOLVED | BackfillForecastStatus.ARCHIVED:
                        return True
                return False
            case BackfillForecastStatus.RESOLVED:
                return next_ == BackfillForecastStatus.ARCHIVED
            case BackfillForecastStatus.REOPENED:
                match next_:
                    case BackfillForecastStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.sample_rate * self.budget, 2)

    def copy(self) -> BackfillForecast:
        return BackfillForecast(
            code=self.code,
            label=self.label,
            description=self.description,
            notes=self.notes,
            sample_rate=self.sample_rate,
            reviewer=self.reviewer,
            budget=self.budget,
            job_id=self.job_id,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_backfill_forecast(code: str, label: str) -> BackfillForecast:
    """Starts a backfill forecast in status open."""
    return BackfillForecast(
        code=code,
        label=label,
        description="",
        notes="",
        sample_rate=0.0,
        reviewer="",
        budget=0.0,
        job_id="",
        segment="",
        status=BackfillForecastStatus.OPEN,
    )


class BackfillForecastStore(Protocol):
    """Keeps backfill forecasts by code."""

    def find(self, code: str) -> BackfillForecast | None: ...

    def save(self, item: BackfillForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillForecast]: ...


@dataclass
class MemoryBackfillForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillForecast]
    order: list[str]

    def find(self, code: str) -> BackfillForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillForecast) -> None:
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

    def list(self) -> list[BackfillForecast]:
        out: list[BackfillForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_forecast_store() -> BackfillForecastStore:
    return MemoryBackfillForecastStore(items={}, order=[])


@dataclass
class CachedBackfillForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillForecastStore
    entries: dict[str, BackfillForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillForecast]:
        return self.inner.list()


def new_cached_backfill_forecast_store(
    inner: MemoryBackfillForecastStore,
    ttl: int,
    clock: Clock,
) -> BackfillForecastStore:
    return CachedBackfillForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillForecastQuery:
    """Selects backfill forecasts. Empty fields match all."""

    segment: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillForecast]) -> list[BackfillForecast]:
        matched: list[BackfillForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_forecasts(store: BackfillForecastStore, query: BackfillForecastQuery) -> list[BackfillForecast]:
    return query.apply(store.list())


class BackfillForecastStep(Protocol):
    """One step of the backfill forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillForecast, value: float) -> float: ...


@dataclass
class MinimumBackfillForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentBackfillForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: BackfillForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBackfillForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BackfillForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBackfillForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBackfillForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBackfillForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillForecastEngine:
    """Runs the backfill forecast steps in order and keeps a trace of each."""

    steps: list[BackfillForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillForecast) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_forecast_engine() -> BackfillForecastEngine:
    return BackfillForecastEngine(
        steps=[MinimumBackfillForecastAdjuster(minimum=34.7), SegmentBackfillForecastAdjuster(factors={"north": 0.77, "east": 1.31}), TieredBackfillForecastAdjuster(bounds=[1583.0, 7887.0], rates=[1.15, 1.15]), RoundingBackfillForecastAdjuster(step=5.0), PercentBackfillForecastAdjuster(percent=7.7), CapBackfillForecastAdjuster(cap=14407.0)],
        trace=[],
        floor=3.8,
        ceiling=17850.6,
    )


@dataclass
class BackfillForecastView:
    """How screens and exports show a backfill forecast."""

    code_text: str
    label: str
    description: str
    notes: str
    sample_rate: str
    reviewer: str
    budget: str
    job_id: str
    segment: str
    status_label: str


def to_backfill_forecast_view(item: BackfillForecast) -> BackfillForecastView:
    return BackfillForecastView(
        code_text=item.code,
        label=item.label,
        description=item.description,
        notes=item.notes,
        sample_rate=format(item.sample_rate, ".2f"),
        reviewer=item.reviewer,
        budget=format(item.budget, ".2f"),
        job_id=item.job_id,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_forecast_views(items: list[BackfillForecast]) -> list[BackfillForecastView]:
    views: list[BackfillForecastView] = []
    for item in items:
        views.append(to_backfill_forecast_view(item))
    return views


def sum_backfill_forecast_view(view: BackfillForecastView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_budget = float(view.budget)
    return parsed_sample_rate + parsed_budget


def merge_backfill_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def backfill_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 676.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 676.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_backfill_forecast_code(code: str) -> str:
    """Puts a backfill forecast code in its canonical BF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BF-"):
        return clean
    return f"BF-{clean.replace(' ', '-')}"
