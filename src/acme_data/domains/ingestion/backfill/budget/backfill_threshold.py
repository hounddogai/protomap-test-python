"""Backfill thresholds: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class BackfillThresholdStatus(StrEnum):
    """Where a backfill threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BackfillThreshold:
    """One backfill threshold, with what the planners need to act on it."""

    code: str
    title: str
    attempts: int
    feature_name: str
    notes: str
    window_days: int
    amount: float
    accuracy: float
    status: BackfillThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BackfillThresholdStatus) -> bool:
        match self.status:
            case BackfillThresholdStatus.PLANNED:
                match next_:
                    case BackfillThresholdStatus.IN_PROGRESS:
                        return True
                return False
            case BackfillThresholdStatus.SCHEDULED:
                return next_ == BackfillThresholdStatus.COMPLETED or next_ == BackfillThresholdStatus.CANCELLED
            case BackfillThresholdStatus.IN_PROGRESS:
                match next_:
                    case BackfillThresholdStatus.CANCELLED:
                        return True
                return False
            case BackfillThresholdStatus.COMPLETED:
                match next_:
                    case BackfillThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(float(self.attempts) - float(self.window_days), 2)

    def copy(self) -> BackfillThreshold:
        return BackfillThreshold(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            feature_name=self.feature_name,
            notes=self.notes,
            window_days=self.window_days,
            amount=self.amount,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_backfill_threshold(code: str, title: str) -> BackfillThreshold:
    """Starts a backfill threshold in status planned."""
    return BackfillThreshold(
        code=code,
        title=title,
        attempts=0,
        feature_name="",
        notes="",
        window_days=0,
        amount=0.0,
        accuracy=0.0,
        status=BackfillThresholdStatus.PLANNED,
    )


class BackfillThresholdRule(Protocol):
    """A rule a backfill threshold must pass. Check returns its problems, or none."""

    def check(self, item: BackfillThreshold) -> list[str]: ...


@dataclass
class BackfillThresholdRequiredTitleRule:
    message: str

    def check(self, item: BackfillThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillThresholdNotesLengthRule:
    max_length: int

    def check(self, item: BackfillThreshold) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillThresholdRequiredNotesRule:
    message: str

    def check(self, item: BackfillThreshold) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillThresholdAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BackfillThreshold) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillThresholdRequiredCodeRule:
    message: str

    def check(self, item: BackfillThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillThresholdValidator:
    """Runs every rule of a backfill threshold."""

    rules: list[BackfillThresholdRule]

    def validate(self, item: BackfillThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_threshold_validator() -> BackfillThresholdValidator:
    return BackfillThresholdValidator(
        rules=[BackfillThresholdRequiredTitleRule(message="backfill threshold needs this field"), BackfillThresholdNotesLengthRule(max_length=255), BackfillThresholdRequiredNotesRule(message="backfill threshold needs this field"), BackfillThresholdAccuracyRangeRule(min=6.1, max=591.5), BackfillThresholdRequiredCodeRule(message="backfill threshold needs a value")],
    )


class BackfillThresholdStore(Protocol):
    """Keeps backfill thresholds by code."""

    def find(self, code: str) -> BackfillThreshold | None: ...

    def save(self, item: BackfillThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillThreshold]: ...


@dataclass
class MemoryBackfillThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillThreshold]
    order: list[str]

    def find(self, code: str) -> BackfillThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillThreshold) -> None:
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

    def list(self) -> list[BackfillThreshold]:
        out: list[BackfillThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_threshold_store() -> BackfillThresholdStore:
    return MemoryBackfillThresholdStore(items={}, order=[])


@dataclass
class CachedBackfillThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillThresholdStore
    entries: dict[str, BackfillThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillThreshold]:
        return self.inner.list()


def new_cached_backfill_threshold_store(
    inner: MemoryBackfillThresholdStore,
    ttl: int,
    clock: Clock,
) -> BackfillThresholdStore:
    return CachedBackfillThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillThresholdQuery:
    """Selects backfill thresholds. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillThreshold]) -> list[BackfillThreshold]:
        matched: list[BackfillThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_thresholds(
    store: BackfillThresholdStore,
    query: BackfillThresholdQuery,
) -> list[BackfillThreshold]:
    return query.apply(store.list())


class BackfillThresholdFactor(Protocol):
    """One step of the backfill threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillThreshold, value: float) -> float: ...


@dataclass
class BackfillThresholdAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: BackfillThreshold, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumBackfillThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BackfillThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBackfillThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBackfillThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBackfillThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBackfillThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillThresholdEngine:
    """Runs the backfill threshold steps in order and keeps a trace of each."""

    steps: list[BackfillThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BackfillThreshold) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[BackfillThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_backfill_threshold_engine(flags: Registry) -> BackfillThresholdEngine:
    return BackfillThresholdEngine(
        steps=[BackfillThresholdAmountOffsetAdjuster(weight=1.16), MinimumBackfillThresholdAdjuster(minimum=45.9), FlaggedBackfillThresholdAdjuster(flags=flags, flag="backfill-threshold-tiered", percent=6.5), CapBackfillThresholdAdjuster(cap=1356.0), RoundingBackfillThresholdAdjuster(step=5.0), PercentBackfillThresholdAdjuster(percent=-12.9)],
        trace=[],
        floor=2.1,
        ceiling=26487.8,
    )


def backfill_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def backfill_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def backfill_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_backfill_threshold(score: float) -> str:
    """Names the band a backfill threshold score falls in."""
    if score < 18.4:
        return "watch"
    if score < 58.4:
        return "ok"
    if score < 78.3:
        return "high"
    if score < 82.8:
        return "minimal"
    return "critical"
