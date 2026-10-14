"""Regional cell run forecasts: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCellRunForecastStatus(StrEnum):
    """Where a regional cell run forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalCellRunForecast:
    """A regional cell run forecast. Its code is unique within a tenant."""

    code: str
    name: str
    feature_name: str
    updated_at: int
    source: str
    summary: str
    score: float
    bytes_scanned: int
    status: RegionalCellRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCellRunForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalCellRunForecastStatus) -> bool:
        match self.status:
            case RegionalCellRunForecastStatus.CREATED:
                match next_:
                    case RegionalCellRunForecastStatus.PUBLISHED:
                        return True
                return False
            case RegionalCellRunForecastStatus.VALIDATED:
                match next_:
                    case RegionalCellRunForecastStatus.PUBLISHED | RegionalCellRunForecastStatus.RETIRED:
                        return True
                return False
            case RegionalCellRunForecastStatus.PUBLISHED:
                match next_:
                    case RegionalCellRunForecastStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCellRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cell run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'regional cell run forecast'} {self.code}"

    def net_load(self) -> float:
        return round(self.score - float(self.updated_at), 2)

    def copy(self) -> RegionalCellRunForecast:
        return RegionalCellRunForecast(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            updated_at=self.updated_at,
            source=self.source,
            summary=self.summary,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_cell_run_forecast(code: str, name: str) -> RegionalCellRunForecast:
    """Starts a regional cell run forecast in status created."""
    return RegionalCellRunForecast(
        code=code,
        name=name,
        feature_name="",
        updated_at=0,
        source="",
        summary="",
        score=0.0,
        bytes_scanned=0,
        status=RegionalCellRunForecastStatus.CREATED,
    )


class RegionalCellRunForecastRule(Protocol):
    """A rule a regional cell run forecast must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCellRunForecast) -> list[str]: ...


@dataclass
class RegionalCellRunForecastNameLengthRule:
    max_length: int

    def check(self, item: RegionalCellRunForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCellRunForecastRequiredCodeRule:
    message: str

    def check(self, item: RegionalCellRunForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCellRunForecastScoreRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCellRunForecast) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class RegionalCellRunForecastUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCellRunForecast) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RegionalCellRunForecastAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalCellRunForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class RegionalCellRunForecastValidator:
    """Runs every rule of a regional cell run forecast."""

    rules: list[RegionalCellRunForecastRule]

    def validate(self, item: RegionalCellRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCellRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCellRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cell_run_forecast_validator() -> RegionalCellRunForecastValidator:
    return RegionalCellRunForecastValidator(
        rules=[RegionalCellRunForecastNameLengthRule(max_length=3600), RegionalCellRunForecastRequiredCodeRule(message="regional cell run forecast needs a value"), RegionalCellRunForecastScoreRangeRule(min=3.7, max=1231.2), RegionalCellRunForecastUpdatedAtRangeRule(min=16, max=3600), RegionalCellRunForecastAllowedNameRule(allowed=["fallback", "lenient"])],
    )


class RegionalCellRunForecastStore(Protocol):
    """Keeps regional cell run forecasts by code."""

    def find(self, code: str) -> RegionalCellRunForecast | None: ...

    def save(self, item: RegionalCellRunForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCellRunForecast]: ...


@dataclass
class MemoryRegionalCellRunForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCellRunForecast]
    order: list[str]

    def find(self, code: str) -> RegionalCellRunForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCellRunForecast) -> None:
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

    def list(self) -> list[RegionalCellRunForecast]:
        out: list[RegionalCellRunForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cell_run_forecast_store() -> RegionalCellRunForecastStore:
    return MemoryRegionalCellRunForecastStore(items={}, order=[])


@dataclass
class CachedRegionalCellRunForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCellRunForecastStore
    entries: dict[str, RegionalCellRunForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCellRunForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCellRunForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCellRunForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCellRunForecast]:
        return self.inner.list()


def new_cached_regional_cell_run_forecast_store(
    inner: MemoryRegionalCellRunForecastStore,
    ttl: int,
    clock: Clock,
) -> RegionalCellRunForecastStore:
    return CachedRegionalCellRunForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCellRunForecastQuery:
    """Selects regional cell run forecasts. Empty fields match all."""

    source: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCellRunForecast) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCellRunForecast]) -> list[RegionalCellRunForecast]:
        matched: list[RegionalCellRunForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cell_run_forecasts(
    store: RegionalCellRunForecastStore,
    query: RegionalCellRunForecastQuery,
) -> list[RegionalCellRunForecast]:
    return query.apply(store.list())


class RegionalCellRunForecastModifier(Protocol):
    """One step of the regional cell run forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCellRunForecast, value: float) -> float: ...


@dataclass
class TieredRegionalCellRunForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCellRunForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceRegionalCellRunForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: RegionalCellRunForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalCellRunForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCellRunForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCellRunForecastEngine:
    """Runs the regional cell run forecast steps in order and keeps a trace of each."""

    steps: list[RegionalCellRunForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalCellRunForecast) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[RegionalCellRunForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_cell_run_forecast_engine() -> RegionalCellRunForecastEngine:
    return RegionalCellRunForecastEngine(
        steps=[TieredRegionalCellRunForecastAdjuster(bounds=[3891.0, 5982.0, 8106.0], rates=[0.9, 1.03, 1.02]), SourceRegionalCellRunForecastAdjuster(factors={"retail": 0.92, "online": 0.98}), PercentRegionalCellRunForecastAdjuster(percent=-22.6)],
        trace=[],
        floor=3.3,
        ceiling=3290.7,
    )


@dataclass
class RegionalCellRunForecastReport:
    """Totals of regional cell run forecasts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_regional_cell_run_forecast_report(
    title: str,
    items: list[RegionalCellRunForecast],
    clock: Clock,
) -> RegionalCellRunForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalCellRunForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalCellRunForecastManager:
    """Moves regional cell run forecasts through their life cycle and keeps a journal of what it did."""

    store: RegionalCellRunForecastStore
    validator: RegionalCellRunForecastValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCellRunForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCellRunForecastStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCellRunForecastStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_cell_run_forecast_manager(
    store: RegionalCellRunForecastStore,
    clock: Clock,
) -> RegionalCellRunForecastManager:
    return RegionalCellRunForecastManager(
        store=store,
        validator=default_regional_cell_run_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_cell_run_forecast_engine(),
    )


def regional_cell_run_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def regional_cell_run_forecast_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
