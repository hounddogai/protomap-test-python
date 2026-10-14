"""Snapshot forecasts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SnapshotForecastStatus(StrEnum):
    """Where a snapshot forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SnapshotForecast:
    """One snapshot forecast, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    threshold: float
    sample_rate: float
    status: SnapshotForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SnapshotForecastStatus) -> bool:
        match self.status:
            case SnapshotForecastStatus.PLANNED:
                return next_ == SnapshotForecastStatus.COMPLETED
            case SnapshotForecastStatus.SCHEDULED:
                return next_ == SnapshotForecastStatus.COMPLETED
            case SnapshotForecastStatus.IN_PROGRESS:
                match next_:
                    case SnapshotForecastStatus.COMPLETED | SnapshotForecastStatus.CANCELLED:
                        return True
                return False
            case SnapshotForecastStatus.COMPLETED:
                match next_:
                    case SnapshotForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.threshold - self.sample_rate, 2)

    def copy(self) -> SnapshotForecast:
        return SnapshotForecast(
            code=self.code,
            name=self.name,
            partition=self.partition,
            threshold=self.threshold,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_snapshot_forecast(code: str, name: str) -> SnapshotForecast:
    """Starts a snapshot forecast in status planned."""
    return SnapshotForecast(
        code=code,
        name=name,
        partition="",
        threshold=0.0,
        sample_rate=0.0,
        status=SnapshotForecastStatus.PLANNED,
    )


class SnapshotForecastRule(Protocol):
    """A rule a snapshot forecast must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotForecast) -> list[str]: ...


@dataclass
class SnapshotForecastRequiredNameRule:
    message: str

    def check(self, item: SnapshotForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotForecastRequiredCodeRule:
    message: str

    def check(self, item: SnapshotForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotForecastThresholdRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotForecast) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotForecastValidator:
    """Runs every rule of a snapshot forecast."""

    rules: list[SnapshotForecastRule]

    def validate(self, item: SnapshotForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_forecast_validator() -> SnapshotForecastValidator:
    return SnapshotForecastValidator(
        rules=[SnapshotForecastRequiredNameRule(message="snapshot forecast needs this field"), SnapshotForecastRequiredCodeRule(message="snapshot forecast needs a value"), SnapshotForecastThresholdRangeRule(min=7.6, max=1136.2)],
    )


class SnapshotForecastStore(Protocol):
    """Keeps snapshot forecasts by code."""

    def find(self, code: str) -> SnapshotForecast | None: ...

    def save(self, item: SnapshotForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotForecast]: ...


@dataclass
class MemorySnapshotForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotForecast]
    order: list[str]

    def find(self, code: str) -> SnapshotForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotForecast) -> None:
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

    def list(self) -> list[SnapshotForecast]:
        out: list[SnapshotForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_forecast_store() -> SnapshotForecastStore:
    return MemorySnapshotForecastStore(items={}, order=[])


@dataclass
class CachedSnapshotForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotForecastStore
    entries: dict[str, SnapshotForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotForecast]:
        return self.inner.list()


def new_cached_snapshot_forecast_store(
    inner: MemorySnapshotForecastStore,
    ttl: int,
    clock: Clock,
) -> SnapshotForecastStore:
    return CachedSnapshotForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotForecastQuery:
    """Selects snapshot forecasts. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotForecast]) -> list[SnapshotForecast]:
        matched: list[SnapshotForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_forecasts(store: SnapshotForecastStore, query: SnapshotForecastQuery) -> list[SnapshotForecast]:
    return query.apply(store.list())


class SnapshotForecastStep(Protocol):
    """One step of the snapshot forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotForecast, value: float) -> float: ...


@dataclass
class RoundingSnapshotForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotForecastThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SnapshotForecast, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class NameSnapshotForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SnapshotForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedSnapshotForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSnapshotForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSnapshotForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SnapshotForecastEngine:
    """Runs the snapshot forecast steps in order and keeps a trace of each."""

    steps: list[SnapshotForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotForecast) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_forecast_engine(flags: Registry) -> SnapshotForecastEngine:
    return SnapshotForecastEngine(
        steps=[RoundingSnapshotForecastAdjuster(step=0.25), SnapshotForecastThresholdOffsetAdjuster(weight=0.91), NameSnapshotForecastAdjuster(factors={"online": 1.24, "retail": 0.72}), FlaggedSnapshotForecastAdjuster(flags=flags, flag="snapshot-forecast-regional", percent=8.5), PercentSnapshotForecastAdjuster(percent=-18.0), TieredSnapshotForecastAdjuster(bounds=[1745.0, 8984.0], rates=[0.85, 1.17])],
        trace=[],
        floor=2.1,
        ceiling=52398.2,
    )


@dataclass
class SnapshotForecastManager:
    """Moves snapshot forecasts through their life cycle and keeps a journal of what it did."""

    store: SnapshotForecastStore
    validator: SnapshotForecastValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotForecastStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotForecastStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot forecast {code} not found")
        result = self.engine.run(item)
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


def new_snapshot_forecast_manager(
    store: SnapshotForecastStore,
    clock: Clock,
    flags: Registry,
) -> SnapshotForecastManager:
    return SnapshotForecastManager(
        store=store,
        validator=default_snapshot_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_forecast_engine(flags),
    )


def snapshot_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70495.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70495.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_snapshot_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
