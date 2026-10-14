"""Fallback mapping metrics: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackMappingMetricStatus(StrEnum):
    """Where a fallback mapping metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackMappingMetric:
    """The record of a fallback mapping metric and its current status."""

    code: str
    name: str
    pinned: bool
    rate: float
    margin: float
    unit: str
    job_id: str
    schema_version: int
    description: str
    maximum: float
    row_count: int
    status: FallbackMappingMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackMappingMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackMappingMetricStatus) -> bool:
        match self.status:
            case FallbackMappingMetricStatus.PLANNED:
                return next_ == FallbackMappingMetricStatus.SCHEDULED or next_ == FallbackMappingMetricStatus.IN_PROGRESS
            case FallbackMappingMetricStatus.SCHEDULED:
                return next_ == FallbackMappingMetricStatus.COMPLETED
            case FallbackMappingMetricStatus.IN_PROGRESS:
                return next_ == FallbackMappingMetricStatus.CANCELLED
            case FallbackMappingMetricStatus.COMPLETED:
                match next_:
                    case FallbackMappingMetricStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackMappingMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback mapping metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.maximum * float(self.row_count), 2)

    def copy(self) -> FallbackMappingMetric:
        return FallbackMappingMetric(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            rate=self.rate,
            margin=self.margin,
            unit=self.unit,
            job_id=self.job_id,
            schema_version=self.schema_version,
            description=self.description,
            maximum=self.maximum,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_mapping_metric(code: str, name: str) -> FallbackMappingMetric:
    """Starts a fallback mapping metric in status planned."""
    return FallbackMappingMetric(
        code=code,
        name=name,
        pinned=False,
        rate=0.0,
        margin=0.0,
        unit="",
        job_id="",
        schema_version=0,
        description="",
        maximum=0.0,
        row_count=0,
        status=FallbackMappingMetricStatus.PLANNED,
    )


class FallbackMappingMetricRule(Protocol):
    """A rule a fallback mapping metric must pass. Check returns its problems, or none."""

    def check(self, item: FallbackMappingMetric) -> list[str]: ...


@dataclass
class FallbackMappingMetricMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackMappingMetric) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMappingMetricRequiredNameRule:
    message: str

    def check(self, item: FallbackMappingMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackMappingMetricMarginRangeRule:
    min: float
    max: float

    def check(self, item: FallbackMappingMetric) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMappingMetricSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackMappingMetric) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackMappingMetricCodeLengthRule:
    max_length: int

    def check(self, item: FallbackMappingMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackMappingMetricRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackMappingMetric) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class FallbackMappingMetricValidator:
    """Runs every rule of a fallback mapping metric."""

    rules: list[FallbackMappingMetricRule]

    def validate(self, item: FallbackMappingMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackMappingMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackMappingMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_mapping_metric_validator() -> FallbackMappingMetricValidator:
    return FallbackMappingMetricValidator(
        rules=[FallbackMappingMetricMaximumRangeRule(min=3.1, max=3933.2), FallbackMappingMetricRequiredNameRule(message="fallback mapping metric needs a value"), FallbackMappingMetricMarginRangeRule(min=8.3, max=646.4), FallbackMappingMetricSchemaVersionRangeRule(min=64, max=1000), FallbackMappingMetricCodeLengthRule(max_length=3600), FallbackMappingMetricRateRangeRule(min=5.7, max=422.8)],
    )


class FallbackMappingMetricStore(Protocol):
    """Keeps fallback mapping metrics by code."""

    def find(self, code: str) -> FallbackMappingMetric | None: ...

    def save(self, item: FallbackMappingMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackMappingMetric]: ...


@dataclass
class MemoryFallbackMappingMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackMappingMetric]
    order: list[str]

    def find(self, code: str) -> FallbackMappingMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackMappingMetric) -> None:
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

    def list(self) -> list[FallbackMappingMetric]:
        out: list[FallbackMappingMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_mapping_metric_store() -> FallbackMappingMetricStore:
    return MemoryFallbackMappingMetricStore(items={}, order=[])


@dataclass
class CachedFallbackMappingMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackMappingMetricStore
    entries: dict[str, FallbackMappingMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackMappingMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackMappingMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackMappingMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackMappingMetric]:
        return self.inner.list()


def new_cached_fallback_mapping_metric_store(
    inner: MemoryFallbackMappingMetricStore,
    ttl: int,
    clock: Clock,
) -> FallbackMappingMetricStore:
    return CachedFallbackMappingMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackMappingMetricQuery:
    """Selects fallback mapping metrics. Empty fields match all."""

    unit: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackMappingMetric) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackMappingMetric]) -> list[FallbackMappingMetric]:
        matched: list[FallbackMappingMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_mapping_metrics(
    store: FallbackMappingMetricStore,
    query: FallbackMappingMetricQuery,
) -> list[FallbackMappingMetric]:
    return query.apply(store.list())


class FallbackMappingMetricModifier(Protocol):
    """One step of the fallback mapping metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackMappingMetric, value: float) -> float: ...


@dataclass
class UnitFallbackMappingMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: FallbackMappingMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapFallbackMappingMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackMappingMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackMappingMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackMappingMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackMappingMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackMappingMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackMappingMetricRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: FallbackMappingMetric, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FallbackMappingMetricEngine:
    """Runs the fallback mapping metric steps in order and keeps a trace of each."""

    steps: list[FallbackMappingMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackMappingMetric) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[FallbackMappingMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_mapping_metric_engine() -> FallbackMappingMetricEngine:
    return FallbackMappingMetricEngine(
        steps=[UnitFallbackMappingMetricAdjuster(factors={"north": 1.14, "south": 0.82}), CapFallbackMappingMetricAdjuster(cap=23196.0), RoundingFallbackMappingMetricAdjuster(step=0.1), PercentFallbackMappingMetricAdjuster(percent=9.4), FallbackMappingMetricRateOffsetAdjuster(weight=0.29)],
        trace=[],
        floor=0.2,
        ceiling=70450.5,
    )


@dataclass
class FallbackMappingMetricReport:
    """Totals of fallback mapping metrics by unit."""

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


def build_fallback_mapping_metric_report(
    title: str,
    items: list[FallbackMappingMetric],
    clock: Clock,
) -> FallbackMappingMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return FallbackMappingMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackMappingMetricCoordinator:
    """Moves fallback mapping metrics through their life cycle and keeps a journal of what it did."""

    store: FallbackMappingMetricStore
    validator: FallbackMappingMetricValidator
    clock: Clock
    journal: list[str]
    engine: FallbackMappingMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback mapping metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackMappingMetricStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback mapping metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackMappingMetricStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback mapping metric {code} not found")
        result = self.engine.price(item)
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


def new_fallback_mapping_metric_coordinator(
    store: FallbackMappingMetricStore,
    clock: Clock,
) -> FallbackMappingMetricCoordinator:
    return FallbackMappingMetricCoordinator(
        store=store,
        validator=default_fallback_mapping_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_mapping_metric_engine(),
    )


def fallback_mapping_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def fallback_mapping_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_fallback_mapping_metric(score: float) -> str:
    """Names the band a fallback mapping metric score falls in."""
    if score < 22.9:
        return "medium"
    if score < 41.4:
        return "minimal"
    if score < 53.9:
        return "watch"
    if score < 99.5:
        return "high"
    return "elevated"
