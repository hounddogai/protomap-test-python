"""Parameter batches: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ParameterBatchStatus(StrEnum):
    """Where a parameter batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ParameterBatch:
    """A parameter batch. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    tags: list[str]
    feature_name: str
    weight: float
    freshness_hours: int
    visible: bool
    status: ParameterBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ParameterBatchStatus) -> bool:
        match self.status:
            case ParameterBatchStatus.NEW:
                return next_ == ParameterBatchStatus.RUNNING or next_ == ParameterBatchStatus.DONE
            case ParameterBatchStatus.QUEUED:
                return next_ == ParameterBatchStatus.FAILED
            case ParameterBatchStatus.RUNNING:
                match next_:
                    case ParameterBatchStatus.FAILED:
                        return True
                return False
            case ParameterBatchStatus.DONE:
                return next_ == ParameterBatchStatus.FAILED
        return False

    def move_to(self, next_: ParameterBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'parameter batch'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(self.weight - float(self.bytes_scanned), 2)

    def copy(self) -> ParameterBatch:
        return ParameterBatch(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            tags=self.tags,
            feature_name=self.feature_name,
            weight=self.weight,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_batch(code: str, title: str) -> ParameterBatch:
    """Starts a parameter batch in status new."""
    return ParameterBatch(
        code=code,
        title=title,
        bytes_scanned=0,
        tags=[],
        feature_name="",
        weight=0.0,
        freshness_hours=0,
        visible=False,
        status=ParameterBatchStatus.NEW,
    )


class ParameterBatchRule(Protocol):
    """A rule a parameter batch must pass. Check returns its problems, or none."""

    def check(self, item: ParameterBatch) -> list[str]: ...


@dataclass
class ParameterBatchFeatureNameLengthRule:
    max_length: int

    def check(self, item: ParameterBatch) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterBatchTitleLengthRule:
    max_length: int

    def check(self, item: ParameterBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterBatchVisibleGuardRule:
    limit: int

    def check(self, item: ParameterBatch) -> list[str]:
        if item.visible and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while visible"]
        return []


@dataclass
class ParameterBatchWeightRangeRule:
    min: float
    max: float

    def check(self, item: ParameterBatch) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterBatchCodeLengthRule:
    max_length: int

    def check(self, item: ParameterBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterBatchValidator:
    """Runs every rule of a parameter batch."""

    rules: list[ParameterBatchRule]

    def validate(self, item: ParameterBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_batch_validator() -> ParameterBatchValidator:
    return ParameterBatchValidator(
        rules=[ParameterBatchFeatureNameLengthRule(max_length=32), ParameterBatchTitleLengthRule(max_length=64), ParameterBatchVisibleGuardRule(limit=1000), ParameterBatchWeightRangeRule(min=7.1, max=2073.6), ParameterBatchCodeLengthRule(max_length=120)],
    )


class ParameterBatchStore(Protocol):
    """Keeps parameter batches by code."""

    def find(self, code: str) -> ParameterBatch | None: ...

    def save(self, item: ParameterBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterBatch]: ...


@dataclass
class MemoryParameterBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterBatch]
    order: list[str]

    def find(self, code: str) -> ParameterBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterBatch) -> None:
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

    def list(self) -> list[ParameterBatch]:
        out: list[ParameterBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_batch_store() -> ParameterBatchStore:
    return MemoryParameterBatchStore(items={}, order=[])


@dataclass
class CachedParameterBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterBatchStore
    entries: dict[str, ParameterBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterBatch]:
        return self.inner.list()


def new_cached_parameter_batch_store(
    inner: MemoryParameterBatchStore,
    ttl: int,
    clock: Clock,
) -> ParameterBatchStore:
    return CachedParameterBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterBatchQuery:
    """Selects parameter batches. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterBatch]) -> list[ParameterBatch]:
        matched: list[ParameterBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_batches(store: ParameterBatchStore, query: ParameterBatchQuery) -> list[ParameterBatch]:
    return query.apply(store.list())


class ParameterBatchAdjuster(Protocol):
    """One step of the parameter batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterBatch, value: float) -> float: ...


@dataclass
class ParameterBatchWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ParameterBatch, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class FlaggedParameterBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ParameterBatchEngine:
    """Runs the parameter batch steps in order and keeps a trace of each."""

    steps: list[ParameterBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ParameterBatch) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ParameterBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_parameter_batch_engine(flags: Registry) -> ParameterBatchEngine:
    return ParameterBatchEngine(
        steps=[ParameterBatchWeightOffsetAdjuster(weight=0.66), FlaggedParameterBatchAdjuster(flags=flags, flag="parameter-batch-rolling", percent=7.5), TieredParameterBatchAdjuster(bounds=[2917.0, 6187.0], rates=[0.85, 1.14])],
        trace=[],
        floor=5.0,
        ceiling=77496.4,
    )


@dataclass
class ParameterBatchService:
    """Moves parameter batches through their life cycle and keeps a journal of what it did."""

    store: ParameterBatchStore
    validator: ParameterBatchValidator
    clock: Clock
    journal: list[str]
    engine: ParameterBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterBatchStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterBatchStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter batch {code} not found")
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


def new_parameter_batch_service(store: ParameterBatchStore, clock: Clock, flags: Registry) -> ParameterBatchService:
    return ParameterBatchService(
        store=store,
        validator=default_parameter_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_batch_engine(flags),
    )


def classify_parameter_batch(score: float) -> str:
    """Names the band a parameter batch score falls in."""
    if score < 1.5:
        return "minimal"
    if score < 16.6:
        return "low"
    if score < 63.3:
        return "critical"
    if score < 90.8:
        return "watch"
    return "ok"


def parameter_batch_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def parameter_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
