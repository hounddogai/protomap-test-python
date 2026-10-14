"""Warehouse credit forecasts: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.policy.query_cost_entry import QueryCostEntry
from acme_data.domains.costops.query_cost.policy.query_cost_policy import normalize_query_cost_policy_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditForecastStatus(StrEnum):
    """Where a warehouse credit forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WarehouseCreditForecast:
    """The record of a warehouse credit forecast and its current status."""

    code: str
    name: str
    ratio: float
    freshness_hours: int
    segment: str
    column: str
    watermark: int
    status: WarehouseCreditForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditForecastStatus) -> bool:
        match self.status:
            case WarehouseCreditForecastStatus.PLANNED:
                match next_:
                    case WarehouseCreditForecastStatus.SCHEDULED | WarehouseCreditForecastStatus.IN_PROGRESS:
                        return True
                return False
            case WarehouseCreditForecastStatus.SCHEDULED:
                return next_ == WarehouseCreditForecastStatus.COMPLETED or next_ == WarehouseCreditForecastStatus.CANCELLED
            case WarehouseCreditForecastStatus.IN_PROGRESS:
                match next_:
                    case WarehouseCreditForecastStatus.CANCELLED:
                        return True
                return False
            case WarehouseCreditForecastStatus.COMPLETED:
                match next_:
                    case WarehouseCreditForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'warehouse credit forecast'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.watermark) + float(self.freshness_hours), 2)

    def copy(self) -> WarehouseCreditForecast:
        return WarehouseCreditForecast(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            freshness_hours=self.freshness_hours,
            segment=self.segment,
            column=self.column,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_warehouse_credit_forecast(code: str, name: str) -> WarehouseCreditForecast:
    """Starts a warehouse credit forecast in status planned."""
    return WarehouseCreditForecast(
        code=code,
        name=name,
        ratio=0.0,
        freshness_hours=0,
        segment="",
        column="",
        watermark=0,
        status=WarehouseCreditForecastStatus.PLANNED,
    )


class WarehouseCreditForecastRule(Protocol):
    """A rule a warehouse credit forecast must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditForecast) -> list[str]: ...


@dataclass
class WarehouseCreditForecastSegmentLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditForecast) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditForecastColumnLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditForecast) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditForecastCodeLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditForecastRequiredSegmentRule:
    message: str

    def check(self, item: WarehouseCreditForecast) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditForecastValidator:
    """Runs every rule of a warehouse credit forecast."""

    rules: list[WarehouseCreditForecastRule]

    def validate(self, item: WarehouseCreditForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_forecast_validator() -> WarehouseCreditForecastValidator:
    return WarehouseCreditForecastValidator(
        rules=[WarehouseCreditForecastSegmentLengthRule(max_length=80), WarehouseCreditForecastColumnLengthRule(max_length=32), WarehouseCreditForecastCodeLengthRule(max_length=255), WarehouseCreditForecastRequiredSegmentRule(message="warehouse credit forecast needs a value")],
    )


class WarehouseCreditForecastStore(Protocol):
    """Keeps warehouse credit forecasts by code."""

    def find(self, code: str) -> WarehouseCreditForecast | None: ...

    def save(self, item: WarehouseCreditForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditForecast]: ...


@dataclass
class MemoryWarehouseCreditForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditForecast]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditForecast) -> None:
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

    def list(self) -> list[WarehouseCreditForecast]:
        out: list[WarehouseCreditForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_forecast_store() -> WarehouseCreditForecastStore:
    return MemoryWarehouseCreditForecastStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditForecastStore
    entries: dict[str, WarehouseCreditForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditForecast]:
        return self.inner.list()


def new_cached_warehouse_credit_forecast_store(
    inner: MemoryWarehouseCreditForecastStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditForecastStore:
    return CachedWarehouseCreditForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditForecastQuery:
    """Selects warehouse credit forecasts. Empty fields match all."""

    segment: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditForecast) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditForecast]) -> list[WarehouseCreditForecast]:
        matched: list[WarehouseCreditForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_forecasts(
    store: WarehouseCreditForecastStore,
    query: WarehouseCreditForecastQuery,
) -> list[WarehouseCreditForecast]:
    return query.apply(store.list())


class WarehouseCreditForecastStep(Protocol):
    """One step of the warehouse credit forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditForecast, value: float) -> float: ...


@dataclass
class FlaggedWarehouseCreditForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWarehouseCreditForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WarehouseCreditForecastFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: WarehouseCreditForecast, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class MinimumWarehouseCreditForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentWarehouseCreditForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: WarehouseCreditForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WarehouseCreditForecastEngine:
    """Runs the warehouse credit forecast steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WarehouseCreditForecast) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_warehouse_credit_forecast_engine(flags: Registry) -> WarehouseCreditForecastEngine:
    return WarehouseCreditForecastEngine(
        steps=[FlaggedWarehouseCreditForecastAdjuster(flags=flags, flag="warehouse-credit-forecast-scheduled", percent=-1.6), RoundingWarehouseCreditForecastAdjuster(step=0.1), WarehouseCreditForecastFreshnessHoursOffsetAdjuster(weight=0.01), MinimumWarehouseCreditForecastAdjuster(minimum=6.6), SegmentWarehouseCreditForecastAdjuster(factors={"south": 0.84, "retail": 1.22, "north": 1.17})],
        trace=[],
        floor=4.5,
        ceiling=65622.1,
    )


@dataclass
class WarehouseCreditForecastReport:
    """Totals of warehouse credit forecasts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_warehouse_credit_forecast_report(
    title: str,
    items: list[WarehouseCreditForecast],
    clock: Clock,
) -> WarehouseCreditForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def warehouse_credit_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43578.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43578.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_query_cost_entries_for_forecast(items: list[QueryCostEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_warehouse_credit_forecasts_from_entry(items: list[QueryCostEntry]) -> list[WarehouseCreditForecast]:
    out: list[WarehouseCreditForecast] = []
    for item in items:
        derived = new_warehouse_credit_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_warehouse_credit_forecast(item: WarehouseCreditForecast) -> str:
    return normalize_query_cost_policy_code(item.code)
