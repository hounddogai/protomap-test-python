"""Scheduled measure budgets: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.measure_agreement.scheduled_measure_forecast import (
    ScheduledMeasureForecast,
    scheduled_measure_forecast_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledMeasureBudgetStatus(StrEnum):
    """Where a scheduled measure budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledMeasureBudget:
    """The record of a scheduled measure budget and its current status."""

    code: str
    name: str
    version: int
    amount: float
    maximum: float
    partition: str
    checksum: str
    label: str
    created_at: int
    status: ScheduledMeasureBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMeasureBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMeasureBudgetStatus) -> bool:
        match self.status:
            case ScheduledMeasureBudgetStatus.NEW:
                match next_:
                    case ScheduledMeasureBudgetStatus.QUEUED:
                        return True
                return False
            case ScheduledMeasureBudgetStatus.QUEUED:
                match next_:
                    case ScheduledMeasureBudgetStatus.DONE:
                        return True
                return False
            case ScheduledMeasureBudgetStatus.RUNNING:
                match next_:
                    case ScheduledMeasureBudgetStatus.DONE | ScheduledMeasureBudgetStatus.FAILED:
                        return True
                return False
            case ScheduledMeasureBudgetStatus.DONE:
                match next_:
                    case ScheduledMeasureBudgetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMeasureBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled measure budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_volume(self) -> float:
        return round(self.maximum + float(self.version), 2)

    def copy(self) -> ScheduledMeasureBudget:
        return ScheduledMeasureBudget(
            code=self.code,
            name=self.name,
            version=self.version,
            amount=self.amount,
            maximum=self.maximum,
            partition=self.partition,
            checksum=self.checksum,
            label=self.label,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_measure_budget(code: str, name: str) -> ScheduledMeasureBudget:
    """Starts a scheduled measure budget in status new."""
    return ScheduledMeasureBudget(
        code=code,
        name=name,
        version=0,
        amount=0.0,
        maximum=0.0,
        partition="",
        checksum="",
        label="",
        created_at=0,
        status=ScheduledMeasureBudgetStatus.NEW,
    )


class ScheduledMeasureBudgetRule(Protocol):
    """A rule a scheduled measure budget must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMeasureBudget) -> list[str]: ...


@dataclass
class ScheduledMeasureBudgetAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ScheduledMeasureBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is not allowed"]
        return []


@dataclass
class ScheduledMeasureBudgetVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMeasureBudget) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ScheduledMeasureBudgetPartitionLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureBudget) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureBudgetRequiredNameRule:
    message: str

    def check(self, item: ScheduledMeasureBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMeasureBudgetRequiredPartitionRule:
    message: str

    def check(self, item: ScheduledMeasureBudget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMeasureBudgetMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledMeasureBudget) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMeasureBudgetValidator:
    """Runs every rule of a scheduled measure budget."""

    rules: list[ScheduledMeasureBudgetRule]

    def validate(self, item: ScheduledMeasureBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledMeasureBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMeasureBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_measure_budget_validator() -> ScheduledMeasureBudgetValidator:
    return ScheduledMeasureBudgetValidator(
        rules=[ScheduledMeasureBudgetAllowedChecksumRule(allowed=["tiered", "global"]), ScheduledMeasureBudgetVersionRangeRule(min=16, max=255), ScheduledMeasureBudgetPartitionLengthRule(max_length=255), ScheduledMeasureBudgetRequiredNameRule(message="scheduled measure budget needs a value"), ScheduledMeasureBudgetRequiredPartitionRule(message="scheduled measure budget needs this field"), ScheduledMeasureBudgetMaximumRangeRule(min=0.6, max=4601.7)],
    )


class ScheduledMeasureBudgetStore(Protocol):
    """Keeps scheduled measure budgets by code."""

    def find(self, code: str) -> ScheduledMeasureBudget | None: ...

    def save(self, item: ScheduledMeasureBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMeasureBudget]: ...


@dataclass
class MemoryScheduledMeasureBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMeasureBudget]
    order: list[str]

    def find(self, code: str) -> ScheduledMeasureBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMeasureBudget) -> None:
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

    def list(self) -> list[ScheduledMeasureBudget]:
        out: list[ScheduledMeasureBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_measure_budget_store() -> ScheduledMeasureBudgetStore:
    return MemoryScheduledMeasureBudgetStore(items={}, order=[])


@dataclass
class CachedScheduledMeasureBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMeasureBudgetStore
    entries: dict[str, ScheduledMeasureBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMeasureBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMeasureBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMeasureBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMeasureBudget]:
        return self.inner.list()


def new_cached_scheduled_measure_budget_store(
    inner: MemoryScheduledMeasureBudgetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMeasureBudgetStore:
    return CachedScheduledMeasureBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMeasureBudgetQuery:
    """Selects scheduled measure budgets. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMeasureBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMeasureBudget]) -> list[ScheduledMeasureBudget]:
        matched: list[ScheduledMeasureBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_measure_budgets(
    store: ScheduledMeasureBudgetStore,
    query: ScheduledMeasureBudgetQuery,
) -> list[ScheduledMeasureBudget]:
    return query.apply(store.list())


class ScheduledMeasureBudgetModifier(Protocol):
    """One step of the scheduled measure budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMeasureBudget, value: float) -> float: ...


@dataclass
class MinimumScheduledMeasureBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledMeasureBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledMeasureBudgetCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: ScheduledMeasureBudget, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class NameScheduledMeasureBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledMeasureBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledMeasureBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMeasureBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledMeasureBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledMeasureBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledMeasureBudgetEngine:
    """Runs the scheduled measure budget steps in order and keeps a trace of each."""

    steps: list[ScheduledMeasureBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledMeasureBudget) -> float:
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

    def evaluate_all(self, items: list[ScheduledMeasureBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_measure_budget_engine() -> ScheduledMeasureBudgetEngine:
    return ScheduledMeasureBudgetEngine(
        steps=[MinimumScheduledMeasureBudgetAdjuster(minimum=12.4), ScheduledMeasureBudgetCreatedAtOffsetAdjuster(weight=1.1), NameScheduledMeasureBudgetAdjuster(factors={"east": 0.91, "online": 0.94, "west": 0.84}), PercentScheduledMeasureBudgetAdjuster(percent=-16.2), TieredScheduledMeasureBudgetAdjuster(bounds=[7926.0, 9137.0], rates=[0.81, 0.88])],
        trace=[],
        floor=2.6,
        ceiling=49343.2,
    )


@dataclass
class ScheduledMeasureBudgetView:
    """How screens and exports show a scheduled measure budget."""

    code: str
    name: str
    version: str
    amount: str
    maximum: str
    partition_text: str
    checksum_text: str
    label_text: str
    created_at: str
    status_label: str


def to_scheduled_measure_budget_view(item: ScheduledMeasureBudget) -> ScheduledMeasureBudgetView:
    return ScheduledMeasureBudgetView(
        code=truncate(item.code, 80),
        name=item.name,
        version=str(item.version),
        amount=format(item.amount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        partition_text=item.partition,
        checksum_text=item.checksum,
        label_text=truncate(item.label, 120),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_measure_budget_views(items: list[ScheduledMeasureBudget]) -> list[ScheduledMeasureBudgetView]:
    views: list[ScheduledMeasureBudgetView] = []
    for item in items:
        views.append(to_scheduled_measure_budget_view(item))
    return views


def sum_scheduled_measure_budget_view(view: ScheduledMeasureBudgetView) -> float:
    parsed_version = int(view.version)
    parsed_amount = float(view.amount)
    parsed_maximum = float(view.maximum)
    return float(parsed_version) + parsed_amount + parsed_maximum


@dataclass
class ScheduledMeasureBudgetReport:
    """Totals of scheduled measure budgets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_scheduled_measure_budget_report(
    title: str,
    items: list[ScheduledMeasureBudget],
    clock: Clock,
) -> ScheduledMeasureBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledMeasureBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledMeasureBudgetService:
    """Moves scheduled measure budgets through their life cycle and keeps a journal of what it did."""

    store: ScheduledMeasureBudgetStore
    validator: ScheduledMeasureBudgetValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledMeasureBudgetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled measure budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledMeasureBudgetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled measure budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledMeasureBudgetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled measure budget {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_measure_budget_service(
    store: ScheduledMeasureBudgetStore,
    clock: Clock,
) -> ScheduledMeasureBudgetService:
    return ScheduledMeasureBudgetService(
        store=store,
        validator=default_scheduled_measure_budget_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_measure_budget_engine(),
    )


def merge_scheduled_measure_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_measure_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def scheduled_measure_budget_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_scheduled_measure_forecasts_for_budget(items: list[ScheduledMeasureForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_measure_budgets_from_forecast(
    items: list[ScheduledMeasureForecast],
) -> list[ScheduledMeasureBudget]:
    out: list[ScheduledMeasureBudget] = []
    for item in items:
        derived = new_scheduled_measure_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_scheduled_measure_budget(item: ScheduledMeasureBudget) -> float:
    return scheduled_measure_forecast_weight(7, True)
