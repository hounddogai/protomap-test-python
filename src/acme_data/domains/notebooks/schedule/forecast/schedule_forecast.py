"""Schedule forecasts: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.rollup.notebook_draft import NotebookDraft, notebook_draft_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduleForecastStatus(StrEnum):
    """Where a schedule forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduleForecast:
    """A schedule forecast. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    label: str
    starts_at: int
    budget: float
    drift: float
    ends_at: int
    threshold: float
    row_count: int
    ceiling: float
    status: ScheduleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduleForecastStatus) -> bool:
        match self.status:
            case ScheduleForecastStatus.REQUESTED:
                match next_:
                    case ScheduleForecastStatus.REVOKED:
                        return True
                return False
            case ScheduleForecastStatus.GRANTED:
                match next_:
                    case ScheduleForecastStatus.REVOKED | ScheduleForecastStatus.EXPIRED:
                        return True
                return False
            case ScheduleForecastStatus.REVOKED:
                return next_ == ScheduleForecastStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(self.budget - self.ceiling, 2)

    def copy(self) -> ScheduleForecast:
        return ScheduleForecast(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            label=self.label,
            starts_at=self.starts_at,
            budget=self.budget,
            drift=self.drift,
            ends_at=self.ends_at,
            threshold=self.threshold,
            row_count=self.row_count,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_schedule_forecast(code: str, title: str) -> ScheduleForecast:
    """Starts a schedule forecast in status requested."""
    return ScheduleForecast(
        code=code,
        title=title,
        job_id="",
        label="",
        starts_at=0,
        budget=0.0,
        drift=0.0,
        ends_at=0,
        threshold=0.0,
        row_count=0,
        ceiling=0.0,
        status=ScheduleForecastStatus.REQUESTED,
    )


class ScheduleForecastStore(Protocol):
    """Keeps schedule forecasts by code."""

    def find(self, code: str) -> ScheduleForecast | None: ...

    def save(self, item: ScheduleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleForecast]: ...


@dataclass
class MemoryScheduleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleForecast]
    order: list[str]

    def find(self, code: str) -> ScheduleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleForecast) -> None:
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

    def list(self) -> list[ScheduleForecast]:
        out: list[ScheduleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_forecast_store() -> ScheduleForecastStore:
    return MemoryScheduleForecastStore(items={}, order=[])


@dataclass
class CachedScheduleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleForecastStore
    entries: dict[str, ScheduleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleForecast]:
        return self.inner.list()


def new_cached_schedule_forecast_store(
    inner: MemoryScheduleForecastStore,
    ttl: int,
    clock: Clock,
) -> ScheduleForecastStore:
    return CachedScheduleForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleForecastQuery:
    """Selects schedule forecasts. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleForecast]) -> list[ScheduleForecast]:
        matched: list[ScheduleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_forecasts(store: ScheduleForecastStore, query: ScheduleForecastQuery) -> list[ScheduleForecast]:
    return query.apply(store.list())


class ScheduleForecastModifier(Protocol):
    """One step of the schedule forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleForecast, value: float) -> float: ...


@dataclass
class PercentScheduleForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleScheduleForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduleForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduleForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduleForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduleForecastThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ScheduleForecast, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class MinimumScheduleForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduleForecastEngine:
    """Runs the schedule forecast steps in order and keeps a trace of each."""

    steps: list[ScheduleForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduleForecast) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_schedule_forecast_engine(flags: Registry) -> ScheduleForecastEngine:
    return ScheduleForecastEngine(
        steps=[PercentScheduleForecastAdjuster(percent=15.6), TitleScheduleForecastAdjuster(factors={"west": 0.96, "east": 0.78}), FlaggedScheduleForecastAdjuster(flags=flags, flag="schedule-forecast-batched", percent=9.0), RoundingScheduleForecastAdjuster(step=0.25), ScheduleForecastThresholdOffsetAdjuster(weight=1.41), MinimumScheduleForecastAdjuster(minimum=42.6)],
        trace=[],
        floor=3.6,
        ceiling=2396.3,
    )


@dataclass
class ScheduleForecastView:
    """How screens and exports show a schedule forecast."""

    code: str
    title: str
    job_id: str
    label: str
    starts_at: str
    budget: str
    drift: str
    ends_at_text: str
    threshold: str
    row_count: str
    ceiling: str
    status_label: str


def to_schedule_forecast_view(item: ScheduleForecast) -> ScheduleForecastView:
    return ScheduleForecastView(
        code=item.code,
        title=item.title,
        job_id=item.job_id,
        label=truncate(item.label, 80),
        starts_at=str(item.starts_at),
        budget=format(item.budget, ".2f"),
        drift=format(item.drift, ".2f"),
        ends_at_text=str(item.ends_at),
        threshold=format(item.threshold, ".2f"),
        row_count=str(item.row_count),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_forecast_views(items: list[ScheduleForecast]) -> list[ScheduleForecastView]:
    views: list[ScheduleForecastView] = []
    for item in items:
        views.append(to_schedule_forecast_view(item))
    return views


def sum_schedule_forecast_view(view: ScheduleForecastView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_budget = float(view.budget)
    parsed_drift = float(view.drift)
    return float(parsed_starts_at) + parsed_budget + parsed_drift


@dataclass
class ScheduleForecastReport:
    """Totals of schedule forecasts by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_schedule_forecast_report(
    title: str,
    items: list[ScheduleForecast],
    clock: Clock,
) -> ScheduleForecastReport:
    groups: dict[str, list[ScheduleForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduleForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ScheduleForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def schedule_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48658.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48658.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schedule_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_schedule_forecast(score: float) -> str:
    """Names the band a schedule forecast score falls in."""
    if score < 32.0:
        return "watch"
    if score < 55.1:
        return "ok"
    return "low"


def summarize_notebook_drafts_for_forecast(items: list[NotebookDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_schedule_forecasts_from_draft(items: list[NotebookDraft]) -> list[ScheduleForecast]:
    out: list[ScheduleForecast] = []
    for item in items:
        derived = new_schedule_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_schedule_forecast(item: ScheduleForecast) -> str:
    return notebook_draft_bucket(item.projected_load())
