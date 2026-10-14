"""Dimension rollups: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionRollupStatus(StrEnum):
    """Where a dimension rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DimensionRollup:
    """The record of a dimension rollup and its current status."""

    code: str
    name: str
    attempts: int
    active: bool
    expires_at: int
    summary: str
    created_at: int
    label: str
    phone: str
    reviewer: str
    status: DimensionRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DimensionRollupStatus) -> bool:
        match self.status:
            case DimensionRollupStatus.NEW:
                return next_ == DimensionRollupStatus.DONE
            case DimensionRollupStatus.QUEUED:
                return next_ == DimensionRollupStatus.RUNNING or next_ == DimensionRollupStatus.DONE
            case DimensionRollupStatus.RUNNING:
                return next_ == DimensionRollupStatus.FAILED
            case DimensionRollupStatus.DONE:
                return next_ == DimensionRollupStatus.FAILED
        return False

    def move_to(self, next_: DimensionRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(float(self.created_at) + float(self.expires_at), 2)

    def copy(self) -> DimensionRollup:
        return DimensionRollup(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            active=self.active,
            expires_at=self.expires_at,
            summary=self.summary,
            created_at=self.created_at,
            label=self.label,
            phone=self.phone,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_rollup(code: str, name: str) -> DimensionRollup:
    """Starts a dimension rollup in status new."""
    return DimensionRollup(
        code=code,
        name=name,
        attempts=0,
        active=False,
        expires_at=0,
        summary="",
        created_at=0,
        label="",
        phone="",
        reviewer="",
        status=DimensionRollupStatus.NEW,
    )


class DimensionRollupRule(Protocol):
    """A rule a dimension rollup must pass. Check returns its problems, or none."""

    def check(self, item: DimensionRollup) -> list[str]: ...


@dataclass
class DimensionRollupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DimensionRollup) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionRollupRequiredCodeRule:
    message: str

    def check(self, item: DimensionRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionRollupSummaryLengthRule:
    max_length: int

    def check(self, item: DimensionRollup) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionRollupExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: DimensionRollup) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class DimensionRollupNameLengthRule:
    max_length: int

    def check(self, item: DimensionRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionRollupValidator:
    """Runs every rule of a dimension rollup."""

    rules: list[DimensionRollupRule]

    def validate(self, item: DimensionRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_rollup_validator() -> DimensionRollupValidator:
    return DimensionRollupValidator(
        rules=[DimensionRollupAttemptsRangeRule(min=64, max=64), DimensionRollupRequiredCodeRule(message="dimension rollup needs an entry"), DimensionRollupSummaryLengthRule(max_length=3600), DimensionRollupExpiresAtRangeRule(min=64, max=255), DimensionRollupNameLengthRule(max_length=3600)],
    )


class DimensionRollupStore(Protocol):
    """Keeps dimension rollups by code."""

    def find(self, code: str) -> DimensionRollup | None: ...

    def save(self, item: DimensionRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionRollup]: ...


@dataclass
class MemoryDimensionRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionRollup]
    order: list[str]

    def find(self, code: str) -> DimensionRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionRollup) -> None:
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

    def list(self) -> list[DimensionRollup]:
        out: list[DimensionRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_rollup_store() -> DimensionRollupStore:
    return MemoryDimensionRollupStore(items={}, order=[])


@dataclass
class CachedDimensionRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionRollupStore
    entries: dict[str, DimensionRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionRollup]:
        return self.inner.list()


def new_cached_dimension_rollup_store(
    inner: MemoryDimensionRollupStore,
    ttl: int,
    clock: Clock,
) -> DimensionRollupStore:
    return CachedDimensionRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionRollupQuery:
    """Selects dimension rollups. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionRollup]) -> list[DimensionRollup]:
        matched: list[DimensionRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_rollups(store: DimensionRollupStore, query: DimensionRollupQuery) -> list[DimensionRollup]:
    return query.apply(store.list())


class DimensionRollupModifier(Protocol):
    """One step of the dimension rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionRollup, value: float) -> float: ...


@dataclass
class MinimumDimensionRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DimensionRollupCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: DimensionRollup, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class TieredDimensionRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDimensionRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDimensionRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDimensionRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DimensionRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DimensionRollupEngine:
    """Runs the dimension rollup steps in order and keeps a trace of each."""

    steps: list[DimensionRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DimensionRollup) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[DimensionRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dimension_rollup_engine() -> DimensionRollupEngine:
    return DimensionRollupEngine(
        steps=[MinimumDimensionRollupAdjuster(minimum=28.5), DimensionRollupCreatedAtOffsetAdjuster(weight=1.9), TieredDimensionRollupAdjuster(bounds=[630.0, 1027.0, 1396.0, 6007.0], rates=[1.08, 0.81, 1.05, 0.98]), RoundingDimensionRollupAdjuster(step=1.0), PercentDimensionRollupAdjuster(percent=-10.9), NameDimensionRollupAdjuster(factors={"central": 0.89, "online": 0.74, "north": 0.97})],
        trace=[],
        floor=3.1,
        ceiling=46246.6,
    )


@dataclass
class DimensionRollupReport:
    """Totals of dimension rollups by name."""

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


def build_dimension_rollup_report(title: str, items: list[DimensionRollup], clock: Clock) -> DimensionRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return DimensionRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionRollupService:
    """Moves dimension rollups through their life cycle and keeps a journal of what it did."""

    store: DimensionRollupStore
    validator: DimensionRollupValidator
    clock: Clock
    journal: list[str]
    engine: DimensionRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionRollupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionRollupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension rollup {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_dimension_rollup_service(store: DimensionRollupStore, clock: Clock) -> DimensionRollupService:
    return DimensionRollupService(
        store=store,
        validator=default_dimension_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_rollup_engine(),
    )


def merge_dimension_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dimension_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2662.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2662.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dimension_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
