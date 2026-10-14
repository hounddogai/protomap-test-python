"""Batched evaluation forecasts: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedEvaluationForecastStatus(StrEnum):
    """Where a batched evaluation forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedEvaluationForecast:
    """One batched evaluation forecast, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    partition: str
    row_count: int
    name: str
    unit: str
    phone: str
    watermark: int
    owner_id: str
    status: BatchedEvaluationForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedEvaluationForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedEvaluationForecastStatus) -> bool:
        match self.status:
            case BatchedEvaluationForecastStatus.NEW:
                match next_:
                    case BatchedEvaluationForecastStatus.RUNNING:
                        return True
                return False
            case BatchedEvaluationForecastStatus.QUEUED:
                return next_ == BatchedEvaluationForecastStatus.FAILED
            case BatchedEvaluationForecastStatus.RUNNING:
                match next_:
                    case BatchedEvaluationForecastStatus.FAILED:
                        return True
                return False
            case BatchedEvaluationForecastStatus.DONE:
                return next_ == BatchedEvaluationForecastStatus.FAILED
        return False

    def move_to(self, next_: BatchedEvaluationForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched evaluation forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(float(self.freshness_hours) + float(self.row_count), 2)

    def copy(self) -> BatchedEvaluationForecast:
        return BatchedEvaluationForecast(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            partition=self.partition,
            row_count=self.row_count,
            name=self.name,
            unit=self.unit,
            phone=self.phone,
            watermark=self.watermark,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_evaluation_forecast(code: str, title: str) -> BatchedEvaluationForecast:
    """Starts a batched evaluation forecast in status new."""
    return BatchedEvaluationForecast(
        code=code,
        title=title,
        freshness_hours=0,
        partition="",
        row_count=0,
        name="",
        unit="",
        phone="",
        watermark=0,
        owner_id="",
        status=BatchedEvaluationForecastStatus.NEW,
    )


class BatchedEvaluationForecastRule(Protocol):
    """A rule a batched evaluation forecast must pass. Check returns its problems, or none."""

    def check(self, item: BatchedEvaluationForecast) -> list[str]: ...


@dataclass
class BatchedEvaluationForecastRequiredPartitionRule:
    message: str

    def check(self, item: BatchedEvaluationForecast) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedEvaluationForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: BatchedEvaluationForecast) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class BatchedEvaluationForecastCodeLengthRule:
    max_length: int

    def check(self, item: BatchedEvaluationForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedEvaluationForecastAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: BatchedEvaluationForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is blocked"]
        return []


@dataclass
class BatchedEvaluationForecastPartitionLengthRule:
    max_length: int

    def check(self, item: BatchedEvaluationForecast) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedEvaluationForecastTitleLengthRule:
    max_length: int

    def check(self, item: BatchedEvaluationForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedEvaluationForecastValidator:
    """Runs every rule of a batched evaluation forecast."""

    rules: list[BatchedEvaluationForecastRule]

    def validate(self, item: BatchedEvaluationForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedEvaluationForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedEvaluationForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_evaluation_forecast_validator() -> BatchedEvaluationForecastValidator:
    return BatchedEvaluationForecastValidator(
        rules=[BatchedEvaluationForecastRequiredPartitionRule(message="batched evaluation forecast needs a value"), BatchedEvaluationForecastRowCountRangeRule(min=64, max=3600), BatchedEvaluationForecastCodeLengthRule(max_length=32), BatchedEvaluationForecastAllowedPhoneRule(allowed=["primary", "capped", "scheduled"]), BatchedEvaluationForecastPartitionLengthRule(max_length=255), BatchedEvaluationForecastTitleLengthRule(max_length=255)],
    )


class BatchedEvaluationForecastStore(Protocol):
    """Keeps batched evaluation forecasts by code."""

    def find(self, code: str) -> BatchedEvaluationForecast | None: ...

    def save(self, item: BatchedEvaluationForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedEvaluationForecast]: ...


@dataclass
class MemoryBatchedEvaluationForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedEvaluationForecast]
    order: list[str]

    def find(self, code: str) -> BatchedEvaluationForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedEvaluationForecast) -> None:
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

    def list(self) -> list[BatchedEvaluationForecast]:
        out: list[BatchedEvaluationForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_evaluation_forecast_store() -> BatchedEvaluationForecastStore:
    return MemoryBatchedEvaluationForecastStore(items={}, order=[])


@dataclass
class CachedBatchedEvaluationForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedEvaluationForecastStore
    entries: dict[str, BatchedEvaluationForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedEvaluationForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedEvaluationForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedEvaluationForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedEvaluationForecast]:
        return self.inner.list()


def new_cached_batched_evaluation_forecast_store(
    inner: MemoryBatchedEvaluationForecastStore,
    ttl: int,
    clock: Clock,
) -> BatchedEvaluationForecastStore:
    return CachedBatchedEvaluationForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedEvaluationForecastQuery:
    """Selects batched evaluation forecasts. Empty fields match all."""

    unit: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedEvaluationForecast) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedEvaluationForecast]) -> list[BatchedEvaluationForecast]:
        matched: list[BatchedEvaluationForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_evaluation_forecasts(
    store: BatchedEvaluationForecastStore,
    query: BatchedEvaluationForecastQuery,
) -> list[BatchedEvaluationForecast]:
    return query.apply(store.list())


class BatchedEvaluationForecastAdjuster(Protocol):
    """One step of the batched evaluation forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedEvaluationForecast, value: float) -> float: ...


@dataclass
class TieredBatchedEvaluationForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedEvaluationForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedEvaluationForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedEvaluationForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedEvaluationForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedEvaluationForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedEvaluationForecastEngine:
    """Runs the batched evaluation forecast steps in order and keeps a trace of each."""

    steps: list[BatchedEvaluationForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedEvaluationForecast) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedEvaluationForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_evaluation_forecast_engine() -> BatchedEvaluationForecastEngine:
    return BatchedEvaluationForecastEngine(
        steps=[TieredBatchedEvaluationForecastAdjuster(bounds=[6101.0, 6204.0, 6510.0], rates=[1.08, 0.83, 1.0]), MinimumBatchedEvaluationForecastAdjuster(minimum=0.7), RoundingBatchedEvaluationForecastAdjuster(step=0.1)],
        trace=[],
        floor=1.8,
        ceiling=44795.2,
    )


@dataclass
class BatchedEvaluationForecastReport:
    """Totals of batched evaluation forecasts by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_batched_evaluation_forecast_report(
    title: str,
    items: list[BatchedEvaluationForecast],
    clock: Clock,
) -> BatchedEvaluationForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return BatchedEvaluationForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedEvaluationForecastService:
    """Moves batched evaluation forecasts through their life cycle and keeps a journal of what it did."""

    store: BatchedEvaluationForecastStore
    validator: BatchedEvaluationForecastValidator
    clock: Clock
    journal: list[str]
    engine: BatchedEvaluationForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedEvaluationForecastStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedEvaluationForecastStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation forecast {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_batched_evaluation_forecast_service(
    store: BatchedEvaluationForecastStore,
    clock: Clock,
) -> BatchedEvaluationForecastService:
    return BatchedEvaluationForecastService(
        store=store,
        validator=default_batched_evaluation_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_evaluation_forecast_engine(),
    )


def batched_evaluation_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_evaluation_forecast_code(code: str) -> str:
    """Puts a batched evaluation forecast code in its canonical BEF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BEF-"):
        return clean
    return f"BEF-{clean.replace(' ', '-')}"


def classify_batched_evaluation_forecast(score: float) -> str:
    """Names the band a batched evaluation forecast score falls in."""
    if score < 44.5:
        return "high"
    if score < 45.7:
        return "critical"
    return "minimal"
