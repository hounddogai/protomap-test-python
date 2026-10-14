"""Query cost forecasts: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.baseline.lenient_chargeback_mapping import LenientChargebackMapping
from acme_data.domains.costops.chargeback.baseline.primary_chargeback_baseline import (
    normalize_primary_chargeback_baseline_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class QueryCostForecastStatus(StrEnum):
    """Where a query cost forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryCostForecast:
    """One query cost forecast, with what the planners need to act on it."""

    code: str
    name: str
    region: str
    schema_version: int
    created_at: int
    budget: float
    title: str
    quantity: int
    model_id: str
    freshness_hours: int
    status: QueryCostForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryCostForecastStatus) -> bool:
        match self.status:
            case QueryCostForecastStatus.PLANNED:
                return next_ == QueryCostForecastStatus.IN_PROGRESS
            case QueryCostForecastStatus.SCHEDULED:
                match next_:
                    case QueryCostForecastStatus.COMPLETED:
                        return True
                return False
            case QueryCostForecastStatus.IN_PROGRESS:
                return next_ == QueryCostForecastStatus.COMPLETED or next_ == QueryCostForecastStatus.CANCELLED
            case QueryCostForecastStatus.COMPLETED:
                match next_:
                    case QueryCostForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'query cost forecast'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.schema_version) * float(self.quantity), 2)

    def copy(self) -> QueryCostForecast:
        return QueryCostForecast(
            code=self.code,
            name=self.name,
            region=self.region,
            schema_version=self.schema_version,
            created_at=self.created_at,
            budget=self.budget,
            title=self.title,
            quantity=self.quantity,
            model_id=self.model_id,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_query_cost_forecast(code: str, name: str) -> QueryCostForecast:
    """Starts a query cost forecast in status planned."""
    return QueryCostForecast(
        code=code,
        name=name,
        region="",
        schema_version=0,
        created_at=0,
        budget=0.0,
        title="",
        quantity=0,
        model_id="",
        freshness_hours=0,
        status=QueryCostForecastStatus.PLANNED,
    )


class QueryCostForecastRule(Protocol):
    """A rule a query cost forecast must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostForecast) -> list[str]: ...


@dataclass
class QueryCostForecastRequiredRegionRule:
    message: str

    def check(self, item: QueryCostForecast) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostForecastCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostForecastSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostForecast) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostForecastBudgetRangeRule:
    min: float
    max: float

    def check(self, item: QueryCostForecast) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostForecastRegionLengthRule:
    max_length: int

    def check(self, item: QueryCostForecast) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostForecastCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostForecast) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class QueryCostForecastValidator:
    """Runs every rule of a query cost forecast."""

    rules: list[QueryCostForecastRule]

    def validate(self, item: QueryCostForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryCostForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_forecast_validator() -> QueryCostForecastValidator:
    return QueryCostForecastValidator(
        rules=[QueryCostForecastRequiredRegionRule(message="query cost forecast needs this field"), QueryCostForecastCodePrefixRule(prefix="X"), QueryCostForecastSchemaVersionRangeRule(min=16, max=255), QueryCostForecastBudgetRangeRule(min=3.5, max=2246.5), QueryCostForecastRegionLengthRule(max_length=32), QueryCostForecastCreatedAtRangeRule(min=255, max=1000)],
    )


class QueryCostForecastStore(Protocol):
    """Keeps query cost forecasts by code."""

    def find(self, code: str) -> QueryCostForecast | None: ...

    def save(self, item: QueryCostForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostForecast]: ...


@dataclass
class MemoryQueryCostForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostForecast]
    order: list[str]

    def find(self, code: str) -> QueryCostForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostForecast) -> None:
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

    def list(self) -> list[QueryCostForecast]:
        out: list[QueryCostForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_forecast_store() -> QueryCostForecastStore:
    return MemoryQueryCostForecastStore(items={}, order=[])


@dataclass
class CachedQueryCostForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostForecastStore
    entries: dict[str, QueryCostForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostForecast]:
        return self.inner.list()


def new_cached_query_cost_forecast_store(
    inner: MemoryQueryCostForecastStore,
    ttl: int,
    clock: Clock,
) -> QueryCostForecastStore:
    return CachedQueryCostForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostForecastQuery:
    """Selects query cost forecasts. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostForecast) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostForecast]) -> list[QueryCostForecast]:
        matched: list[QueryCostForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_forecasts(
    store: QueryCostForecastStore,
    query: QueryCostForecastQuery,
) -> list[QueryCostForecast]:
    return query.apply(store.list())


@dataclass
class QueryCostForecastReport:
    """Totals of query cost forecasts by region."""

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


def build_query_cost_forecast_report(
    title: str,
    items: list[QueryCostForecast],
    clock: Clock,
) -> QueryCostForecastReport:
    groups: dict[str, list[QueryCostForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QueryCostForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return QueryCostForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def query_cost_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def query_cost_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_query_cost_forecast(score: float) -> str:
    """Names the band a query cost forecast score falls in."""
    if score < 7.4:
        return "ok"
    if score < 7.9:
        return "high"
    return "low"


def summarize_lenient_chargeback_mappings_for_forecast(items: list[LenientChargebackMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_query_cost_forecasts_from_mapping(items: list[LenientChargebackMapping]) -> list[QueryCostForecast]:
    out: list[QueryCostForecast] = []
    for item in items:
        derived = new_query_cost_forecast(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_query_cost_forecast(item: QueryCostForecast) -> str:
    return normalize_primary_chargeback_baseline_code(item.code)
