"""Manual schedule forecasts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualScheduleForecastStatus(StrEnum):
    """Where a manual schedule forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualScheduleForecast:
    """The record of a manual schedule forecast and its current status."""

    code: str
    label: str
    checksum: str
    priority: int
    attempts: int
    status: ManualScheduleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualScheduleForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualScheduleForecastStatus) -> bool:
        match self.status:
            case ManualScheduleForecastStatus.NEW:
                match next_:
                    case ManualScheduleForecastStatus.RUNNING | ManualScheduleForecastStatus.DONE:
                        return True
                return False
            case ManualScheduleForecastStatus.QUEUED:
                return next_ == ManualScheduleForecastStatus.RUNNING or next_ == ManualScheduleForecastStatus.FAILED
            case ManualScheduleForecastStatus.RUNNING:
                return next_ == ManualScheduleForecastStatus.DONE or next_ == ManualScheduleForecastStatus.FAILED
            case ManualScheduleForecastStatus.DONE:
                match next_:
                    case ManualScheduleForecastStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualScheduleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schedule forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(float(self.attempts) - float(self.priority), 2)

    def copy(self) -> ManualScheduleForecast:
        return ManualScheduleForecast(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            priority=self.priority,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_schedule_forecast(code: str, label: str) -> ManualScheduleForecast:
    """Starts a manual schedule forecast in status new."""
    return ManualScheduleForecast(
        code=code,
        label=label,
        checksum="",
        priority=0,
        attempts=0,
        status=ManualScheduleForecastStatus.NEW,
    )


class ManualScheduleForecastRule(Protocol):
    """A rule a manual schedule forecast must pass. Check returns its problems, or none."""

    def check(self, item: ManualScheduleForecast) -> list[str]: ...


@dataclass
class ManualScheduleForecastChecksumLengthRule:
    max_length: int

    def check(self, item: ManualScheduleForecast) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualScheduleForecastRequiredCodeRule:
    message: str

    def check(self, item: ManualScheduleForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualScheduleForecastRequiredChecksumRule:
    message: str

    def check(self, item: ManualScheduleForecast) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualScheduleForecastRequiredLabelRule:
    message: str

    def check(self, item: ManualScheduleForecast) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualScheduleForecastValidator:
    """Runs every rule of a manual schedule forecast."""

    rules: list[ManualScheduleForecastRule]

    def validate(self, item: ManualScheduleForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualScheduleForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualScheduleForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_schedule_forecast_validator() -> ManualScheduleForecastValidator:
    return ManualScheduleForecastValidator(
        rules=[ManualScheduleForecastChecksumLengthRule(max_length=120), ManualScheduleForecastRequiredCodeRule(message="manual schedule forecast needs this field"), ManualScheduleForecastRequiredChecksumRule(message="manual schedule forecast needs this field"), ManualScheduleForecastRequiredLabelRule(message="manual schedule forecast needs a value")],
    )


class ManualScheduleForecastStore(Protocol):
    """Keeps manual schedule forecasts by code."""

    def find(self, code: str) -> ManualScheduleForecast | None: ...

    def save(self, item: ManualScheduleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualScheduleForecast]: ...


@dataclass
class MemoryManualScheduleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualScheduleForecast]
    order: list[str]

    def find(self, code: str) -> ManualScheduleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualScheduleForecast) -> None:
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

    def list(self) -> list[ManualScheduleForecast]:
        out: list[ManualScheduleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_schedule_forecast_store() -> ManualScheduleForecastStore:
    return MemoryManualScheduleForecastStore(items={}, order=[])


@dataclass
class CachedManualScheduleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualScheduleForecastStore
    entries: dict[str, ManualScheduleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualScheduleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualScheduleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualScheduleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualScheduleForecast]:
        return self.inner.list()


def new_cached_manual_schedule_forecast_store(
    inner: MemoryManualScheduleForecastStore,
    ttl: int,
    clock: Clock,
) -> ManualScheduleForecastStore:
    return CachedManualScheduleForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualScheduleForecastQuery:
    """Selects manual schedule forecasts. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualScheduleForecast) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualScheduleForecast]) -> list[ManualScheduleForecast]:
        matched: list[ManualScheduleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_schedule_forecasts(
    store: ManualScheduleForecastStore,
    query: ManualScheduleForecastQuery,
) -> list[ManualScheduleForecast]:
    return query.apply(store.list())


class ManualScheduleForecastStep(Protocol):
    """One step of the manual schedule forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualScheduleForecast, value: float) -> float: ...


@dataclass
class RoundingManualScheduleForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualScheduleForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualScheduleForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualScheduleForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualScheduleForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualScheduleForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualScheduleForecastEngine:
    """Runs the manual schedule forecast steps in order and keeps a trace of each."""

    steps: list[ManualScheduleForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualScheduleForecast) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ManualScheduleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_schedule_forecast_engine() -> ManualScheduleForecastEngine:
    return ManualScheduleForecastEngine(
        steps=[RoundingManualScheduleForecastAdjuster(step=0.5), MinimumManualScheduleForecastAdjuster(minimum=30.8), PercentManualScheduleForecastAdjuster(percent=-10.5)],
        trace=[],
        floor=4.0,
        ceiling=14090.8,
    )


@dataclass
class ManualScheduleForecastManager:
    """Moves manual schedule forecasts through their life cycle and keeps a journal of what it did."""

    store: ManualScheduleForecastStore
    validator: ManualScheduleForecastValidator
    clock: Clock
    journal: list[str]
    engine: ManualScheduleForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schedule forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualScheduleForecastStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schedule forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualScheduleForecastStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schedule forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_schedule_forecast_manager(
    store: ManualScheduleForecastStore,
    clock: Clock,
) -> ManualScheduleForecastManager:
    return ManualScheduleForecastManager(
        store=store,
        validator=default_manual_schedule_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_schedule_forecast_engine(),
    )


def classify_manual_schedule_forecast(score: float) -> str:
    """Names the band a manual schedule forecast score falls in."""
    if score < 18.1:
        return "critical"
    if score < 33.4:
        return "high"
    if score < 36.7:
        return "medium"
    if score < 61.1:
        return "ok"
    return "watch"


def manual_schedule_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24572.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24572.0:
            break
        spent += amount
        accepted += 1
    return accepted
