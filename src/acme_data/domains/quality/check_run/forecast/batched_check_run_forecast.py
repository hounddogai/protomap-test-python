"""Batched check run forecasts: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedCheckRunForecastStatus(StrEnum):
    """Where a batched check run forecast is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedCheckRunForecast:
    """A batched check run forecast as the check run team keeps it."""

    code: str
    title: str
    freshness_hours: int
    floor_value: float
    margin: float
    feature_name: str
    sample_rate: float
    sequence: int
    minimum: float
    country: str
    status: BatchedCheckRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCheckRunForecastStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedCheckRunForecastStatus) -> bool:
        match self.status:
            case BatchedCheckRunForecastStatus.IDLE:
                return next_ == BatchedCheckRunForecastStatus.READY or next_ == BatchedCheckRunForecastStatus.DRAINING
            case BatchedCheckRunForecastStatus.WARMING:
                match next_:
                    case BatchedCheckRunForecastStatus.READY:
                        return True
                return False
            case BatchedCheckRunForecastStatus.READY:
                return next_ == BatchedCheckRunForecastStatus.DRAINING
            case BatchedCheckRunForecastStatus.DRAINING:
                return next_ == BatchedCheckRunForecastStatus.STOPPED
        return False

    def move_to(self, next_: BatchedCheckRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched check run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched check run forecast'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.minimum - self.margin, 2)

    def copy(self) -> BatchedCheckRunForecast:
        return BatchedCheckRunForecast(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            floor_value=self.floor_value,
            margin=self.margin,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            sequence=self.sequence,
            minimum=self.minimum,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_check_run_forecast(code: str, title: str) -> BatchedCheckRunForecast:
    """Starts a batched check run forecast in status idle."""
    return BatchedCheckRunForecast(
        code=code,
        title=title,
        freshness_hours=0,
        floor_value=0.0,
        margin=0.0,
        feature_name="",
        sample_rate=0.0,
        sequence=0,
        minimum=0.0,
        country="",
        status=BatchedCheckRunForecastStatus.IDLE,
    )


class BatchedCheckRunForecastRule(Protocol):
    """A rule a batched check run forecast must pass. Check returns its problems, or none."""

    def check(self, item: BatchedCheckRunForecast) -> list[str]: ...


@dataclass
class BatchedCheckRunForecastRequiredFeatureNameRule:
    message: str

    def check(self, item: BatchedCheckRunForecast) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedCheckRunForecastFeatureNameLengthRule:
    max_length: int

    def check(self, item: BatchedCheckRunForecast) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedCheckRunForecastCodePrefixRule:
    prefix: str

    def check(self, item: BatchedCheckRunForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedCheckRunForecastValidator:
    """Runs every rule of a batched check run forecast."""

    rules: list[BatchedCheckRunForecastRule]

    def validate(self, item: BatchedCheckRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedCheckRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedCheckRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_check_run_forecast_validator() -> BatchedCheckRunForecastValidator:
    return BatchedCheckRunForecastValidator(
        rules=[BatchedCheckRunForecastRequiredFeatureNameRule(message="batched check run forecast needs this field"), BatchedCheckRunForecastFeatureNameLengthRule(max_length=32), BatchedCheckRunForecastCodePrefixRule(prefix="X")],
    )


class BatchedCheckRunForecastStore(Protocol):
    """Keeps batched check run forecasts by code."""

    def find(self, code: str) -> BatchedCheckRunForecast | None: ...

    def save(self, item: BatchedCheckRunForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCheckRunForecast]: ...


@dataclass
class MemoryBatchedCheckRunForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCheckRunForecast]
    order: list[str]

    def find(self, code: str) -> BatchedCheckRunForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCheckRunForecast) -> None:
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

    def list(self) -> list[BatchedCheckRunForecast]:
        out: list[BatchedCheckRunForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_check_run_forecast_store() -> BatchedCheckRunForecastStore:
    return MemoryBatchedCheckRunForecastStore(items={}, order=[])


@dataclass
class CachedBatchedCheckRunForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCheckRunForecastStore
    entries: dict[str, BatchedCheckRunForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCheckRunForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCheckRunForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCheckRunForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCheckRunForecast]:
        return self.inner.list()


def new_cached_batched_check_run_forecast_store(
    inner: MemoryBatchedCheckRunForecastStore,
    ttl: int,
    clock: Clock,
) -> BatchedCheckRunForecastStore:
    return CachedBatchedCheckRunForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCheckRunForecastQuery:
    """Selects batched check run forecasts. Empty fields match all."""

    country: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCheckRunForecast) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCheckRunForecast]) -> list[BatchedCheckRunForecast]:
        matched: list[BatchedCheckRunForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_check_run_forecasts(
    store: BatchedCheckRunForecastStore,
    query: BatchedCheckRunForecastQuery,
) -> list[BatchedCheckRunForecast]:
    return query.apply(store.list())


class BatchedCheckRunForecastStep(Protocol):
    """One step of the batched check run forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCheckRunForecast, value: float) -> float: ...


@dataclass
class BatchedCheckRunForecastMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: BatchedCheckRunForecast, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class CountryBatchedCheckRunForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: BatchedCheckRunForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedCheckRunForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedCheckRunForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedCheckRunForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedCheckRunForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedCheckRunForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedCheckRunForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedCheckRunForecastEngine:
    """Runs the batched check run forecast steps in order and keeps a trace of each."""

    steps: list[BatchedCheckRunForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedCheckRunForecast) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCheckRunForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_check_run_forecast_engine(flags: Registry) -> BatchedCheckRunForecastEngine:
    return BatchedCheckRunForecastEngine(
        steps=[BatchedCheckRunForecastMinimumOffsetAdjuster(weight=0.84), CountryBatchedCheckRunForecastAdjuster(factors={"east": 1.17}), FlaggedBatchedCheckRunForecastAdjuster(flags=flags, flag="batched-check-run-forecast-legacy", percent=-9.9), MinimumBatchedCheckRunForecastAdjuster(minimum=20.9), RoundingBatchedCheckRunForecastAdjuster(step=0.25)],
        trace=[],
        floor=1.4,
        ceiling=91200.0,
    )


@dataclass
class BatchedCheckRunForecastReport:
    """Totals of batched check run forecasts by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_batched_check_run_forecast_report(
    title: str,
    items: list[BatchedCheckRunForecast],
    clock: Clock,
) -> BatchedCheckRunForecastReport:
    groups: dict[str, list[BatchedCheckRunForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedCheckRunForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return BatchedCheckRunForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedCheckRunForecastDesk:
    """Moves batched check run forecasts through their life cycle and keeps a journal of what it did."""

    store: BatchedCheckRunForecastStore
    validator: BatchedCheckRunForecastValidator
    clock: Clock
    journal: list[str]
    engine: BatchedCheckRunForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched check run forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedCheckRunForecastStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched check run forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedCheckRunForecastStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched check run forecast {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_check_run_forecast_desk(
    store: BatchedCheckRunForecastStore,
    clock: Clock,
    flags: Registry,
) -> BatchedCheckRunForecastDesk:
    return BatchedCheckRunForecastDesk(
        store=store,
        validator=default_batched_check_run_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_check_run_forecast_engine(flags),
    )


def classify_batched_check_run_forecast(score: float) -> str:
    """Names the band a batched check run forecast score falls in."""
    if score < 39.7:
        return "low"
    if score < 65.9:
        return "critical"
    return "minimal"


def merge_batched_check_run_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
