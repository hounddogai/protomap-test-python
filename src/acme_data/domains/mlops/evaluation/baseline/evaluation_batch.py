"""Evaluation batches: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class EvaluationBatchStatus(StrEnum):
    """Where a evaluation batch is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class EvaluationBatch:
    """A evaluation batch as the evaluation team keeps it."""

    code: str
    label: str
    bytes_scanned: int
    description: str
    null_ratio: float
    capacity: int
    window_days: int
    grace_days: int
    status: EvaluationBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationBatchStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: EvaluationBatchStatus) -> bool:
        match self.status:
            case EvaluationBatchStatus.CREATED:
                match next_:
                    case EvaluationBatchStatus.VALIDATED | EvaluationBatchStatus.RETIRED:
                        return True
                return False
            case EvaluationBatchStatus.VALIDATED:
                match next_:
                    case EvaluationBatchStatus.PUBLISHED:
                        return True
                return False
            case EvaluationBatchStatus.PUBLISHED:
                return next_ == EvaluationBatchStatus.RETIRED
        return False

    def move_to(self, next_: EvaluationBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(self.null_ratio - float(self.bytes_scanned), 2)

    def copy(self) -> EvaluationBatch:
        return EvaluationBatch(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            null_ratio=self.null_ratio,
            capacity=self.capacity,
            window_days=self.window_days,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_evaluation_batch(code: str, label: str) -> EvaluationBatch:
    """Starts a evaluation batch in status created."""
    return EvaluationBatch(
        code=code,
        label=label,
        bytes_scanned=0,
        description="",
        null_ratio=0.0,
        capacity=0,
        window_days=0,
        grace_days=0,
        status=EvaluationBatchStatus.CREATED,
    )


class EvaluationBatchStore(Protocol):
    """Keeps evaluation batches by code."""

    def find(self, code: str) -> EvaluationBatch | None: ...

    def save(self, item: EvaluationBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationBatch]: ...


@dataclass
class MemoryEvaluationBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationBatch]
    order: list[str]

    def find(self, code: str) -> EvaluationBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationBatch) -> None:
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

    def list(self) -> list[EvaluationBatch]:
        out: list[EvaluationBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_batch_store() -> EvaluationBatchStore:
    return MemoryEvaluationBatchStore(items={}, order=[])


@dataclass
class CachedEvaluationBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationBatchStore
    entries: dict[str, EvaluationBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationBatch]:
        return self.inner.list()


def new_cached_evaluation_batch_store(
    inner: MemoryEvaluationBatchStore,
    ttl: int,
    clock: Clock,
) -> EvaluationBatchStore:
    return CachedEvaluationBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationBatchQuery:
    """Selects evaluation batches. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationBatch]) -> list[EvaluationBatch]:
        matched: list[EvaluationBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_batches(store: EvaluationBatchStore, query: EvaluationBatchQuery) -> list[EvaluationBatch]:
    return query.apply(store.list())


class EvaluationBatchStep(Protocol):
    """One step of the evaluation batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationBatch, value: float) -> float: ...


@dataclass
class LabelEvaluationBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: EvaluationBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredEvaluationBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class EvaluationBatchNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: EvaluationBatch, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class CapEvaluationBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedEvaluationBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class EvaluationBatchEngine:
    """Runs the evaluation batch steps in order and keeps a trace of each."""

    steps: list[EvaluationBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: EvaluationBatch) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_evaluation_batch_engine(flags: Registry) -> EvaluationBatchEngine:
    return EvaluationBatchEngine(
        steps=[LabelEvaluationBatchAdjuster(factors={"east": 0.93}), TieredEvaluationBatchAdjuster(bounds=[690.0, 4308.0, 6712.0, 7767.0], rates=[1.07, 0.84, 0.94, 1.06]), EvaluationBatchNullRatioOffsetAdjuster(weight=1.82), CapEvaluationBatchAdjuster(cap=42774.0), FlaggedEvaluationBatchAdjuster(flags=flags, flag="evaluation-batch-regional", percent=3.0)],
        trace=[],
        floor=1.0,
        ceiling=62125.4,
    )


def evaluation_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49735.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49735.0:
            break
        spent += amount
        accepted += 1
    return accepted


def evaluation_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def evaluation_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
