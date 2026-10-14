"""Throttle forecasts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleForecastStatus(StrEnum):
    """Where a throttle forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ThrottleForecast:
    """A throttle forecast. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    tags: list[str]
    pinned: bool
    status: ThrottleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ThrottleForecastStatus) -> bool:
        match self.status:
            case ThrottleForecastStatus.DRAFT:
                match next_:
                    case ThrottleForecastStatus.SUSPENDED | ThrottleForecastStatus.CLOSED:
                        return True
                return False
            case ThrottleForecastStatus.PENDING:
                return next_ == ThrottleForecastStatus.CLOSED
            case ThrottleForecastStatus.ACTIVE:
                match next_:
                    case ThrottleForecastStatus.CLOSED:
                        return True
                return False
            case ThrottleForecastStatus.SUSPENDED:
                return next_ == ThrottleForecastStatus.CLOSED
        return False

    def move_to(self, next_: ThrottleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> ThrottleForecast:
        return ThrottleForecast(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            tags=self.tags,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_throttle_forecast(code: str, title: str) -> ThrottleForecast:
    """Starts a throttle forecast in status draft."""
    return ThrottleForecast(
        code=code,
        title=title,
        threshold=0.0,
        tags=[],
        pinned=False,
        status=ThrottleForecastStatus.DRAFT,
    )


class ThrottleForecastRule(Protocol):
    """A rule a throttle forecast must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleForecast) -> list[str]: ...


@dataclass
class ThrottleForecastPinnedGuardRule:
    limit: float

    def check(self, item: ThrottleForecast) -> list[str]:
        if item.pinned and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ThrottleForecastThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleForecast) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleForecastTitleLengthRule:
    max_length: int

    def check(self, item: ThrottleForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleForecastRequiredTitleRule:
    message: str

    def check(self, item: ThrottleForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleForecastRequiredCodeRule:
    message: str

    def check(self, item: ThrottleForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleForecastCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleForecastValidator:
    """Runs every rule of a throttle forecast."""

    rules: list[ThrottleForecastRule]

    def validate(self, item: ThrottleForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_forecast_validator() -> ThrottleForecastValidator:
    return ThrottleForecastValidator(
        rules=[ThrottleForecastPinnedGuardRule(limit=4.2), ThrottleForecastThresholdRangeRule(min=5.0, max=4672.6), ThrottleForecastTitleLengthRule(max_length=32), ThrottleForecastRequiredTitleRule(message="throttle forecast needs a value"), ThrottleForecastRequiredCodeRule(message="throttle forecast needs a value"), ThrottleForecastCodeLengthRule(max_length=80)],
    )


class ThrottleForecastStore(Protocol):
    """Keeps throttle forecasts by code."""

    def find(self, code: str) -> ThrottleForecast | None: ...

    def save(self, item: ThrottleForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleForecast]: ...


@dataclass
class MemoryThrottleForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleForecast]
    order: list[str]

    def find(self, code: str) -> ThrottleForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleForecast) -> None:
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

    def list(self) -> list[ThrottleForecast]:
        out: list[ThrottleForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_forecast_store() -> ThrottleForecastStore:
    return MemoryThrottleForecastStore(items={}, order=[])


@dataclass
class CachedThrottleForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleForecastStore
    entries: dict[str, ThrottleForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleForecast]:
        return self.inner.list()


def new_cached_throttle_forecast_store(
    inner: MemoryThrottleForecastStore,
    ttl: int,
    clock: Clock,
) -> ThrottleForecastStore:
    return CachedThrottleForecastStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleForecastQuery:
    """Selects throttle forecasts. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleForecast]) -> list[ThrottleForecast]:
        matched: list[ThrottleForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_forecasts(store: ThrottleForecastStore, query: ThrottleForecastQuery) -> list[ThrottleForecast]:
    return query.apply(store.list())


class ThrottleForecastAdjuster(Protocol):
    """One step of the throttle forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleForecast, value: float) -> float: ...


@dataclass
class FlaggedThrottleForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapThrottleForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingThrottleForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ThrottleForecastEngine:
    """Runs the throttle forecast steps in order and keeps a trace of each."""

    steps: list[ThrottleForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ThrottleForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_throttle_forecast_engine(flags: Registry) -> ThrottleForecastEngine:
    return ThrottleForecastEngine(
        steps=[FlaggedThrottleForecastAdjuster(flags=flags, flag="throttle-forecast-batched", percent=4.3), CapThrottleForecastAdjuster(cap=4850.0), RoundingThrottleForecastAdjuster(step=0.25)],
        trace=[],
        floor=1.6,
        ceiling=28132.9,
    )


@dataclass
class ThrottleForecastWorkflow:
    """Moves throttle forecasts through their life cycle and keeps a journal of what it did."""

    store: ThrottleForecastStore
    validator: ThrottleForecastValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleForecastStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle forecast {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_throttle_forecast_workflow(
    store: ThrottleForecastStore,
    clock: Clock,
    flags: Registry,
) -> ThrottleForecastWorkflow:
    return ThrottleForecastWorkflow(
        store=store,
        validator=default_throttle_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_forecast_engine(flags),
    )


def throttle_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_throttle_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_throttle_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
