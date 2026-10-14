"""Steward batches: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class StewardBatchStatus(StrEnum):
    """Where a steward batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StewardBatch:
    """One steward batch, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    accuracy: float
    channel: str
    freshness_hours: int
    status: StewardBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StewardBatchStatus) -> bool:
        match self.status:
            case StewardBatchStatus.PROPOSED:
                match next_:
                    case StewardBatchStatus.APPROVED | StewardBatchStatus.WITHDRAWN:
                        return True
                return False
            case StewardBatchStatus.APPROVED:
                return next_ == StewardBatchStatus.REJECTED or next_ == StewardBatchStatus.WITHDRAWN
            case StewardBatchStatus.REJECTED:
                return next_ == StewardBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: StewardBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) + self.sample_rate, 2)

    def copy(self) -> StewardBatch:
        return StewardBatch(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            accuracy=self.accuracy,
            channel=self.channel,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_steward_batch(code: str, title: str) -> StewardBatch:
    """Starts a steward batch in status proposed."""
    return StewardBatch(
        code=code,
        title=title,
        sample_rate=0.0,
        accuracy=0.0,
        channel="",
        freshness_hours=0,
        status=StewardBatchStatus.PROPOSED,
    )


class StewardBatchRule(Protocol):
    """A rule a steward batch must pass. Check returns its problems, or none."""

    def check(self, item: StewardBatch) -> list[str]: ...


@dataclass
class StewardBatchFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: StewardBatch) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardBatchRequiredTitleRule:
    message: str

    def check(self, item: StewardBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardBatchChannelLengthRule:
    max_length: int

    def check(self, item: StewardBatch) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardBatchAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: StewardBatch) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardBatchValidator:
    """Runs every rule of a steward batch."""

    rules: list[StewardBatchRule]

    def validate(self, item: StewardBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_batch_validator() -> StewardBatchValidator:
    return StewardBatchValidator(
        rules=[StewardBatchFreshnessHoursRangeRule(min=255, max=3600), StewardBatchRequiredTitleRule(message="steward batch needs this field"), StewardBatchChannelLengthRule(max_length=3600), StewardBatchAccuracyRangeRule(min=10.0, max=439.7)],
    )


class StewardBatchStore(Protocol):
    """Keeps steward batches by code."""

    def find(self, code: str) -> StewardBatch | None: ...

    def save(self, item: StewardBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardBatch]: ...


@dataclass
class MemoryStewardBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardBatch]
    order: list[str]

    def find(self, code: str) -> StewardBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardBatch) -> None:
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

    def list(self) -> list[StewardBatch]:
        out: list[StewardBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_batch_store() -> StewardBatchStore:
    return MemoryStewardBatchStore(items={}, order=[])


@dataclass
class CachedStewardBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardBatchStore
    entries: dict[str, StewardBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardBatch]:
        return self.inner.list()


def new_cached_steward_batch_store(inner: MemoryStewardBatchStore, ttl: int, clock: Clock) -> StewardBatchStore:
    return CachedStewardBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardBatchQuery:
    """Selects steward batches. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardBatch) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardBatch]) -> list[StewardBatch]:
        matched: list[StewardBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_batches(store: StewardBatchStore, query: StewardBatchQuery) -> list[StewardBatch]:
    return query.apply(store.list())


class StewardBatchFactor(Protocol):
    """One step of the steward batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardBatch, value: float) -> float: ...


@dataclass
class StewardBatchSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: StewardBatch, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class PercentStewardBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStewardBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStewardBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStewardBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStewardBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StewardBatchEngine:
    """Runs the steward batch steps in order and keeps a trace of each."""

    steps: list[StewardBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardBatch) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_batch_engine() -> StewardBatchEngine:
    return StewardBatchEngine(
        steps=[StewardBatchSampleRateOffsetAdjuster(weight=0.84), PercentStewardBatchAdjuster(percent=11.8), TieredStewardBatchAdjuster(bounds=[5993.0, 8083.0, 8265.0], rates=[1.19, 1.16, 1.06]), RoundingStewardBatchAdjuster(step=0.05), CapStewardBatchAdjuster(cap=43190.0), MinimumStewardBatchAdjuster(minimum=16.6)],
        trace=[],
        floor=2.7,
        ceiling=76795.8,
    )


@dataclass
class StewardBatchWorkflow:
    """Moves steward batches through their life cycle and keeps a journal of what it did."""

    store: StewardBatchStore
    validator: StewardBatchValidator
    clock: Clock
    journal: list[str]
    engine: StewardBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward batch {code} not found")
        result = self.engine.evaluate(item)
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


def new_steward_batch_workflow(store: StewardBatchStore, clock: Clock) -> StewardBatchWorkflow:
    return StewardBatchWorkflow(
        store=store,
        validator=default_steward_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_batch_engine(),
    )


def steward_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_steward_batch(score: float) -> str:
    """Names the band a steward batch score falls in."""
    if score < 3.9:
        return "minimal"
    if score < 16.8:
        return "ok"
    if score < 34.6:
        return "watch"
    if score < 40.6:
        return "high"
    return "critical"
