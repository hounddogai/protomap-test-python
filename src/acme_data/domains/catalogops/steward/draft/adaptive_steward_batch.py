"""Adaptive steward batches: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class AdaptiveStewardBatchStatus(StrEnum):
    """Where a adaptive steward batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveStewardBatch:
    """A adaptive steward batch as the steward team keeps it."""

    code: str
    title: str
    row_count: int
    revision: int
    accuracy: float
    budget: float
    model_id: str
    sample_rate: float
    created_at: int
    margin: float
    score: float
    status: AdaptiveStewardBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveStewardBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveStewardBatchStatus) -> bool:
        match self.status:
            case AdaptiveStewardBatchStatus.PLANNED:
                return next_ == AdaptiveStewardBatchStatus.COMPLETED or next_ == AdaptiveStewardBatchStatus.CANCELLED
            case AdaptiveStewardBatchStatus.SCHEDULED:
                return next_ == AdaptiveStewardBatchStatus.COMPLETED or next_ == AdaptiveStewardBatchStatus.CANCELLED
            case AdaptiveStewardBatchStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveStewardBatchStatus.COMPLETED | AdaptiveStewardBatchStatus.CANCELLED:
                        return True
                return False
            case AdaptiveStewardBatchStatus.COMPLETED:
                match next_:
                    case AdaptiveStewardBatchStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveStewardBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive steward batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_load(self) -> float:
        return round(float(self.revision) - float(self.row_count), 2)

    def copy(self) -> AdaptiveStewardBatch:
        return AdaptiveStewardBatch(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            revision=self.revision,
            accuracy=self.accuracy,
            budget=self.budget,
            model_id=self.model_id,
            sample_rate=self.sample_rate,
            created_at=self.created_at,
            margin=self.margin,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_steward_batch(code: str, title: str) -> AdaptiveStewardBatch:
    """Starts a adaptive steward batch in status planned."""
    return AdaptiveStewardBatch(
        code=code,
        title=title,
        row_count=0,
        revision=0,
        accuracy=0.0,
        budget=0.0,
        model_id="",
        sample_rate=0.0,
        created_at=0,
        margin=0.0,
        score=0.0,
        status=AdaptiveStewardBatchStatus.PLANNED,
    )


class AdaptiveStewardBatchRule(Protocol):
    """A rule a adaptive steward batch must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveStewardBatch) -> list[str]: ...


@dataclass
class AdaptiveStewardBatchRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveStewardBatch) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveStewardBatchModelIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveStewardBatch) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStewardBatchTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveStewardBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStewardBatchCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveStewardBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveStewardBatchValidator:
    """Runs every rule of a adaptive steward batch."""

    rules: list[AdaptiveStewardBatchRule]

    def validate(self, item: AdaptiveStewardBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveStewardBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveStewardBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_steward_batch_validator() -> AdaptiveStewardBatchValidator:
    return AdaptiveStewardBatchValidator(
        rules=[AdaptiveStewardBatchRowCountRangeRule(min=80, max=255), AdaptiveStewardBatchModelIdLengthRule(max_length=16), AdaptiveStewardBatchTitleLengthRule(max_length=255), AdaptiveStewardBatchCodePrefixRule(prefix="ACM")],
    )


class AdaptiveStewardBatchStore(Protocol):
    """Keeps adaptive steward batches by code."""

    def find(self, code: str) -> AdaptiveStewardBatch | None: ...

    def save(self, item: AdaptiveStewardBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveStewardBatch]: ...


@dataclass
class MemoryAdaptiveStewardBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveStewardBatch]
    order: list[str]

    def find(self, code: str) -> AdaptiveStewardBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveStewardBatch) -> None:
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

    def list(self) -> list[AdaptiveStewardBatch]:
        out: list[AdaptiveStewardBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_steward_batch_store() -> AdaptiveStewardBatchStore:
    return MemoryAdaptiveStewardBatchStore(items={}, order=[])


@dataclass
class CachedAdaptiveStewardBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveStewardBatchStore
    entries: dict[str, AdaptiveStewardBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveStewardBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveStewardBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveStewardBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveStewardBatch]:
        return self.inner.list()


def new_cached_adaptive_steward_batch_store(
    inner: MemoryAdaptiveStewardBatchStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveStewardBatchStore:
    return CachedAdaptiveStewardBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveStewardBatchQuery:
    """Selects adaptive steward batches. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveStewardBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveStewardBatch]) -> list[AdaptiveStewardBatch]:
        matched: list[AdaptiveStewardBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_steward_batches(
    store: AdaptiveStewardBatchStore,
    query: AdaptiveStewardBatchQuery,
) -> list[AdaptiveStewardBatch]:
    return query.apply(store.list())


class AdaptiveStewardBatchStep(Protocol):
    """One step of the adaptive steward batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveStewardBatch, value: float) -> float: ...


@dataclass
class TieredAdaptiveStewardBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveStewardBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAdaptiveStewardBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveStewardBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleAdaptiveStewardBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveStewardBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentAdaptiveStewardBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveStewardBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveStewardBatchEngine:
    """Runs the adaptive steward batch steps in order and keeps a trace of each."""

    steps: list[AdaptiveStewardBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveStewardBatch) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveStewardBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_steward_batch_engine() -> AdaptiveStewardBatchEngine:
    return AdaptiveStewardBatchEngine(
        steps=[TieredAdaptiveStewardBatchAdjuster(bounds=[4159.0, 6938.0], rates=[0.97, 0.94]), MinimumAdaptiveStewardBatchAdjuster(minimum=49.8), TitleAdaptiveStewardBatchAdjuster(factors={"south": 1.23, "central": 1.36}), PercentAdaptiveStewardBatchAdjuster(percent=19.6)],
        trace=[],
        floor=3.5,
        ceiling=51077.9,
    )


@dataclass
class AdaptiveStewardBatchCoordinator:
    """Moves adaptive steward batches through their life cycle and keeps a journal of what it did."""

    store: AdaptiveStewardBatchStore
    validator: AdaptiveStewardBatchValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveStewardBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive steward batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveStewardBatchStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive steward batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveStewardBatchStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive steward batch {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_adaptive_steward_batch_coordinator(
    store: AdaptiveStewardBatchStore,
    clock: Clock,
) -> AdaptiveStewardBatchCoordinator:
    return AdaptiveStewardBatchCoordinator(
        store=store,
        validator=default_adaptive_steward_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_steward_batch_engine(),
    )


def adaptive_steward_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def adaptive_steward_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
