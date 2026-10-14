"""Measure variances: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class MeasureVarianceStatus(StrEnum):
    """Where a measure variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MeasureVariance:
    """A measure variance. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    timezone: str
    archived: bool
    duration_minutes: int
    partition: str
    drift: float
    accuracy: float
    budget: float
    status: MeasureVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MeasureVarianceStatus) -> bool:
        match self.status:
            case MeasureVarianceStatus.REQUESTED:
                match next_:
                    case MeasureVarianceStatus.EXPIRED:
                        return True
                return False
            case MeasureVarianceStatus.GRANTED:
                match next_:
                    case MeasureVarianceStatus.EXPIRED:
                        return True
                return False
            case MeasureVarianceStatus.REVOKED:
                return next_ == MeasureVarianceStatus.EXPIRED
        return False

    def move_to(self, next_: MeasureVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(float(self.attempts) + self.accuracy, 2)

    def copy(self) -> MeasureVariance:
        return MeasureVariance(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            timezone=self.timezone,
            archived=self.archived,
            duration_minutes=self.duration_minutes,
            partition=self.partition,
            drift=self.drift,
            accuracy=self.accuracy,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_measure_variance(code: str, title: str) -> MeasureVariance:
    """Starts a measure variance in status requested."""
    return MeasureVariance(
        code=code,
        title=title,
        attempts=0,
        timezone="",
        archived=False,
        duration_minutes=0,
        partition="",
        drift=0.0,
        accuracy=0.0,
        budget=0.0,
        status=MeasureVarianceStatus.REQUESTED,
    )


class MeasureVarianceRule(Protocol):
    """A rule a measure variance must pass. Check returns its problems, or none."""

    def check(self, item: MeasureVariance) -> list[str]: ...


@dataclass
class MeasureVarianceTimezoneLengthRule:
    max_length: int

    def check(self, item: MeasureVariance) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureVarianceRequiredCodeRule:
    message: str

    def check(self, item: MeasureVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureVarianceDriftRangeRule:
    min: float
    max: float

    def check(self, item: MeasureVariance) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class MeasureVarianceRequiredTitleRule:
    message: str

    def check(self, item: MeasureVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureVarianceValidator:
    """Runs every rule of a measure variance."""

    rules: list[MeasureVarianceRule]

    def validate(self, item: MeasureVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_variance_validator() -> MeasureVarianceValidator:
    return MeasureVarianceValidator(
        rules=[MeasureVarianceTimezoneLengthRule(max_length=86400), MeasureVarianceRequiredCodeRule(message="measure variance needs this field"), MeasureVarianceDriftRangeRule(min=5.9, max=2553.2), MeasureVarianceRequiredTitleRule(message="measure variance needs a value")],
    )


class MeasureVarianceStore(Protocol):
    """Keeps measure variances by code."""

    def find(self, code: str) -> MeasureVariance | None: ...

    def save(self, item: MeasureVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureVariance]: ...


@dataclass
class MemoryMeasureVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureVariance]
    order: list[str]

    def find(self, code: str) -> MeasureVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureVariance) -> None:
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

    def list(self) -> list[MeasureVariance]:
        out: list[MeasureVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_variance_store() -> MeasureVarianceStore:
    return MemoryMeasureVarianceStore(items={}, order=[])


@dataclass
class CachedMeasureVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureVarianceStore
    entries: dict[str, MeasureVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureVariance]:
        return self.inner.list()


def new_cached_measure_variance_store(
    inner: MemoryMeasureVarianceStore,
    ttl: int,
    clock: Clock,
) -> MeasureVarianceStore:
    return CachedMeasureVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureVarianceQuery:
    """Selects measure variances. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureVariance]) -> list[MeasureVariance]:
        matched: list[MeasureVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_variances(store: MeasureVarianceStore, query: MeasureVarianceQuery) -> list[MeasureVariance]:
    return query.apply(store.list())


class MeasureVarianceAdjuster(Protocol):
    """One step of the measure variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureVariance, value: float) -> float: ...


@dataclass
class RoundingMeasureVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMeasureVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMeasureVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleMeasureVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MeasureVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MeasureVarianceEngine:
    """Runs the measure variance steps in order and keeps a trace of each."""

    steps: list[MeasureVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MeasureVariance) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[MeasureVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_measure_variance_engine(flags: Registry) -> MeasureVarianceEngine:
    return MeasureVarianceEngine(
        steps=[RoundingMeasureVarianceAdjuster(step=5.0), FlaggedMeasureVarianceAdjuster(flags=flags, flag="measure-variance-regional", percent=-5.4), MinimumMeasureVarianceAdjuster(minimum=44.9), TitleMeasureVarianceAdjuster(factors={"west": 0.99})],
        trace=[],
        floor=2.4,
        ceiling=71673.6,
    )


@dataclass
class MeasureVarianceView:
    """How screens and exports show a measure variance."""

    code: str
    title_text: str
    attempts: str
    timezone_text: str
    archived: str
    duration_minutes: str
    partition: str
    drift: str
    accuracy_text: str
    budget: str
    status_label: str


def to_measure_variance_view(item: MeasureVariance) -> MeasureVarianceView:
    return MeasureVarianceView(
        code=item.code,
        title_text=truncate(item.title, 40),
        attempts=str(item.attempts),
        timezone_text=item.timezone,
        archived=f"{item.archived}",
        duration_minutes=str(item.duration_minutes),
        partition=truncate(item.partition, 64),
        drift=format(item.drift, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_measure_variance_views(items: list[MeasureVariance]) -> list[MeasureVarianceView]:
    views: list[MeasureVarianceView] = []
    for item in items:
        views.append(to_measure_variance_view(item))
    return views


def sum_measure_variance_view(view: MeasureVarianceView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_drift = float(view.drift)
    return float(parsed_attempts) + float(parsed_duration_minutes) + parsed_drift


@dataclass
class MeasureVarianceDesk:
    """Moves measure variances through their life cycle and keeps a journal of what it did."""

    store: MeasureVarianceStore
    validator: MeasureVarianceValidator
    clock: Clock
    journal: list[str]
    engine: MeasureVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureVarianceStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureVarianceStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure variance {code} not found")
        result = self.engine.compute(item)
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


def new_measure_variance_desk(store: MeasureVarianceStore, clock: Clock, flags: Registry) -> MeasureVarianceDesk:
    return MeasureVarianceDesk(
        store=store,
        validator=default_measure_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_variance_engine(flags),
    )


def classify_measure_variance(score: float) -> str:
    """Names the band a measure variance score falls in."""
    if score < 53.6:
        return "watch"
    if score < 79.1:
        return "high"
    if score < 87.7:
        return "low"
    return "medium"


def measure_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def measure_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def measure_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73285.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73285.0:
            break
        spent += amount
        accepted += 1
    return accepted
