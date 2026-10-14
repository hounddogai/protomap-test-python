"""Consumer lag windows: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConsumerLagWindowStatus(StrEnum):
    """Where a consumer lag window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsumerLagWindow:
    """A consumer lag window as the consumer lag team keeps it."""

    code: str
    label: str
    reviewer: str
    row_count: int
    priority: int
    status: ConsumerLagWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagWindowStatus) -> bool:
        match self.status:
            case ConsumerLagWindowStatus.IDLE:
                return next_ == ConsumerLagWindowStatus.WARMING
            case ConsumerLagWindowStatus.WARMING:
                match next_:
                    case ConsumerLagWindowStatus.READY:
                        return True
                return False
            case ConsumerLagWindowStatus.READY:
                return next_ == ConsumerLagWindowStatus.DRAINING
            case ConsumerLagWindowStatus.DRAINING:
                return next_ == ConsumerLagWindowStatus.STOPPED
        return False

    def move_to(self, next_: ConsumerLagWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'consumer lag window'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) * float(self.priority), 2)

    def copy(self) -> ConsumerLagWindow:
        return ConsumerLagWindow(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            row_count=self.row_count,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consumer_lag_window(code: str, label: str) -> ConsumerLagWindow:
    """Starts a consumer lag window in status idle."""
    return ConsumerLagWindow(
        code=code,
        label=label,
        reviewer="",
        row_count=0,
        priority=0,
        status=ConsumerLagWindowStatus.IDLE,
    )


class ConsumerLagWindowRule(Protocol):
    """A rule a consumer lag window must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagWindow) -> list[str]: ...


@dataclass
class ConsumerLagWindowRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagWindow) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsumerLagWindowCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagWindowRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagWindowValidator:
    """Runs every rule of a consumer lag window."""

    rules: list[ConsumerLagWindowRule]

    def validate(self, item: ConsumerLagWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsumerLagWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_window_validator() -> ConsumerLagWindowValidator:
    return ConsumerLagWindowValidator(
        rules=[ConsumerLagWindowRowCountRangeRule(min=1000, max=86400), ConsumerLagWindowCodeLengthRule(max_length=86400), ConsumerLagWindowRequiredCodeRule(message="consumer lag window needs an entry")],
    )


class ConsumerLagWindowStore(Protocol):
    """Keeps consumer lag windows by code."""

    def find(self, code: str) -> ConsumerLagWindow | None: ...

    def save(self, item: ConsumerLagWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagWindow]: ...


@dataclass
class MemoryConsumerLagWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagWindow]
    order: list[str]

    def find(self, code: str) -> ConsumerLagWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagWindow) -> None:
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

    def list(self) -> list[ConsumerLagWindow]:
        out: list[ConsumerLagWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_window_store() -> ConsumerLagWindowStore:
    return MemoryConsumerLagWindowStore(items={}, order=[])


@dataclass
class CachedConsumerLagWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagWindowStore
    entries: dict[str, ConsumerLagWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagWindow]:
        return self.inner.list()


def new_cached_consumer_lag_window_store(
    inner: MemoryConsumerLagWindowStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagWindowStore:
    return CachedConsumerLagWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagWindowQuery:
    """Selects consumer lag windows. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagWindow]) -> list[ConsumerLagWindow]:
        matched: list[ConsumerLagWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_windows(
    store: ConsumerLagWindowStore,
    query: ConsumerLagWindowQuery,
) -> list[ConsumerLagWindow]:
    return query.apply(store.list())


class ConsumerLagWindowStep(Protocol):
    """One step of the consumer lag window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagWindow, value: float) -> float: ...


@dataclass
class TieredConsumerLagWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsumerLagWindowRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: ConsumerLagWindow, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentConsumerLagWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagWindowEngine:
    """Runs the consumer lag window steps in order and keeps a trace of each."""

    steps: list[ConsumerLagWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagWindow) -> float:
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

    def evaluate_all(self, items: list[ConsumerLagWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_window_engine() -> ConsumerLagWindowEngine:
    return ConsumerLagWindowEngine(
        steps=[TieredConsumerLagWindowAdjuster(bounds=[1874.0, 4052.0, 6693.0], rates=[0.92, 0.83, 0.84]), ConsumerLagWindowRowCountOffsetAdjuster(weight=1.32), PercentConsumerLagWindowAdjuster(percent=14.0)],
        trace=[],
        floor=3.3,
        ceiling=35879.5,
    )


@dataclass
class ConsumerLagWindowWorkflow:
    """Moves consumer lag windows through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagWindowStore
    validator: ConsumerLagWindowValidator
    clock: Clock
    journal: list[str]
    engine: ConsumerLagWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag window {code} not found")
        result = self.engine.price(item)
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


def new_consumer_lag_window_workflow(store: ConsumerLagWindowStore, clock: Clock) -> ConsumerLagWindowWorkflow:
    return ConsumerLagWindowWorkflow(
        store=store,
        validator=default_consumer_lag_window_validator(),
        clock=clock,
        journal=[],
        engine=default_consumer_lag_window_engine(),
    )


def merge_consumer_lag_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_consumer_lag_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
