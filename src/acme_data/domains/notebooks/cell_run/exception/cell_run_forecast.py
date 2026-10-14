"""Cell run forecasts: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.entry.schedule_assignment import classify_schedule_assignment
from acme_data.domains.notebooks.schedule.entry.schedule_policy import SchedulePolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunForecastStatus(StrEnum):
    """Where a cell run forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CellRunForecast:
    """A cell run forecast. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    watermark: int
    created_at: int
    status: CellRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CellRunForecastStatus) -> bool:
        match self.status:
            case CellRunForecastStatus.OPEN:
                return next_ == CellRunForecastStatus.IN_REVIEW or next_ == CellRunForecastStatus.RESOLVED
            case CellRunForecastStatus.IN_REVIEW:
                match next_:
                    case CellRunForecastStatus.ARCHIVED:
                        return True
                return False
            case CellRunForecastStatus.RESOLVED:
                return next_ == CellRunForecastStatus.REOPENED
            case CellRunForecastStatus.REOPENED:
                return next_ == CellRunForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: CellRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.created_at) - float(self.watermark), 2)

    def copy(self) -> CellRunForecast:
        return CellRunForecast(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            watermark=self.watermark,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cell_run_forecast(code: str, title: str) -> CellRunForecast:
    """Starts a cell run forecast in status open."""
    return CellRunForecast(
        code=code,
        title=title,
        model_id="",
        watermark=0,
        created_at=0,
        status=CellRunForecastStatus.OPEN,
    )


class CellRunForecastRule(Protocol):
    """A rule a cell run forecast must pass. Check returns its problems, or none."""

    def check(self, item: CellRunForecast) -> list[str]: ...


@dataclass
class CellRunForecastRequiredTitleRule:
    message: str

    def check(self, item: CellRunForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunForecastTitleLengthRule:
    max_length: int

    def check(self, item: CellRunForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunForecastCodePrefixRule:
    prefix: str

    def check(self, item: CellRunForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunForecastCodeLengthRule:
    max_length: int

    def check(self, item: CellRunForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunForecastValidator:
    """Runs every rule of a cell run forecast."""

    rules: list[CellRunForecastRule]

    def validate(self, item: CellRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_forecast_validator() -> CellRunForecastValidator:
    return CellRunForecastValidator(
        rules=[CellRunForecastRequiredTitleRule(message="cell run forecast needs this field"), CellRunForecastTitleLengthRule(max_length=32), CellRunForecastCodePrefixRule(prefix="ACM"), CellRunForecastCodeLengthRule(max_length=3600)],
    )


class CellRunForecastStore(Protocol):
    """Keeps cell run forecasts by code."""

    def find(self, code: str) -> CellRunForecast | None: ...

    def save(self, item: CellRunForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunForecast]: ...


@dataclass
class MemoryCellRunForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunForecast]
    order: list[str]

    def find(self, code: str) -> CellRunForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunForecast) -> None:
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

    def list(self) -> list[CellRunForecast]:
        out: list[CellRunForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_forecast_store() -> CellRunForecastStore:
    return MemoryCellRunForecastStore(items={}, order=[])


@dataclass
class CachedCellRunForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunForecastStore
    entries: dict[str, CellRunForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunForecast]:
        return self.inner.list()


def new_cached_cell_run_forecast_store(
    inner: MemoryCellRunForecastStore,
    ttl: int,
    clock: Clock,
) -> CellRunForecastStore:
    return CachedCellRunForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunForecastQuery:
    """Selects cell run forecasts. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunForecast]) -> list[CellRunForecast]:
        matched: list[CellRunForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_forecasts(store: CellRunForecastStore, query: CellRunForecastQuery) -> list[CellRunForecast]:
    return query.apply(store.list())


class CellRunForecastModifier(Protocol):
    """One step of the cell run forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunForecast, value: float) -> float: ...


@dataclass
class TieredCellRunForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCellRunForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCellRunForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCellRunForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CellRunForecastEngine:
    """Runs the cell run forecast steps in order and keeps a trace of each."""

    steps: list[CellRunForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CellRunForecast) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cell_run_forecast_engine() -> CellRunForecastEngine:
    return CellRunForecastEngine(
        steps=[TieredCellRunForecastAdjuster(bounds=[4096.0, 7179.0, 8558.0], rates=[0.91, 0.82, 1.1]), MinimumCellRunForecastAdjuster(minimum=32.3), RoundingCellRunForecastAdjuster(step=0.05), CapCellRunForecastAdjuster(cap=35658.0)],
        trace=[],
        floor=0.7,
        ceiling=64066.6,
    )


@dataclass
class CellRunForecastView:
    """How screens and exports show a cell run forecast."""

    code: str
    title: str
    model_id_text: str
    watermark: str
    created_at: str
    status_label: str


def to_cell_run_forecast_view(item: CellRunForecast) -> CellRunForecastView:
    return CellRunForecastView(
        code=item.code,
        title=item.title,
        model_id_text=item.model_id,
        watermark=str(item.watermark),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_forecast_views(items: list[CellRunForecast]) -> list[CellRunForecastView]:
    views: list[CellRunForecastView] = []
    for item in items:
        views.append(to_cell_run_forecast_view(item))
    return views


def sum_cell_run_forecast_view(view: CellRunForecastView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_created_at = int(view.created_at)
    return float(parsed_watermark) + float(parsed_created_at)


@dataclass
class CellRunForecastReport:
    """Totals of cell run forecasts by title."""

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


def build_cell_run_forecast_report(title: str, items: list[CellRunForecast], clock: Clock) -> CellRunForecastReport:
    groups: dict[str, list[CellRunForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CellRunForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cell_run_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cell_run_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25728.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25728.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_cell_run_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_cell_run_forecast(score: float) -> str:
    """Names the band a cell run forecast score falls in."""
    if score < 9.2:
        return "high"
    if score < 62.8:
        return "watch"
    return "elevated"


def summarize_schedule_policies_for_forecast(items: list[SchedulePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cell_run_forecasts_from_policy(items: list[SchedulePolicy]) -> list[CellRunForecast]:
    out: list[CellRunForecast] = []
    for item in items:
        derived = new_cell_run_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_cell_run_forecast(item: CellRunForecast) -> str:
    return classify_schedule_assignment(item.weighted_exposure())
