"""Consumer lag batches: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ConsumerLagBatchStatus(StrEnum):
    """Where a consumer lag batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsumerLagBatch:
    """The record of a consumer lag batch and its current status."""

    code: str
    title: str
    category: str
    discount: float
    attempts: int
    unit: str
    ratio: float
    minimum: float
    tags: list[str]
    status: ConsumerLagBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagBatchStatus) -> bool:
        match self.status:
            case ConsumerLagBatchStatus.IDLE:
                return next_ == ConsumerLagBatchStatus.STOPPED
            case ConsumerLagBatchStatus.WARMING:
                match next_:
                    case ConsumerLagBatchStatus.READY | ConsumerLagBatchStatus.STOPPED:
                        return True
                return False
            case ConsumerLagBatchStatus.READY:
                match next_:
                    case ConsumerLagBatchStatus.DRAINING | ConsumerLagBatchStatus.STOPPED:
                        return True
                return False
            case ConsumerLagBatchStatus.DRAINING:
                match next_:
                    case ConsumerLagBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.ratio - self.discount, 2)

    def copy(self) -> ConsumerLagBatch:
        return ConsumerLagBatch(
            code=self.code,
            title=self.title,
            category=self.category,
            discount=self.discount,
            attempts=self.attempts,
            unit=self.unit,
            ratio=self.ratio,
            minimum=self.minimum,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consumer_lag_batch(code: str, title: str) -> ConsumerLagBatch:
    """Starts a consumer lag batch in status idle."""
    return ConsumerLagBatch(
        code=code,
        title=title,
        category="",
        discount=0.0,
        attempts=0,
        unit="",
        ratio=0.0,
        minimum=0.0,
        tags=[],
        status=ConsumerLagBatchStatus.IDLE,
    )


class ConsumerLagBatchStore(Protocol):
    """Keeps consumer lag batches by code."""

    def find(self, code: str) -> ConsumerLagBatch | None: ...

    def save(self, item: ConsumerLagBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagBatch]: ...


@dataclass
class MemoryConsumerLagBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagBatch]
    order: list[str]

    def find(self, code: str) -> ConsumerLagBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagBatch) -> None:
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

    def list(self) -> list[ConsumerLagBatch]:
        out: list[ConsumerLagBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_batch_store() -> ConsumerLagBatchStore:
    return MemoryConsumerLagBatchStore(items={}, order=[])


@dataclass
class CachedConsumerLagBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagBatchStore
    entries: dict[str, ConsumerLagBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagBatch]:
        return self.inner.list()


def new_cached_consumer_lag_batch_store(
    inner: MemoryConsumerLagBatchStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagBatchStore:
    return CachedConsumerLagBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagBatchQuery:
    """Selects consumer lag batches. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagBatch) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagBatch]) -> list[ConsumerLagBatch]:
        matched: list[ConsumerLagBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_batches(store: ConsumerLagBatchStore, query: ConsumerLagBatchQuery) -> list[ConsumerLagBatch]:
    return query.apply(store.list())


class ConsumerLagBatchFactor(Protocol):
    """One step of the consumer lag batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagBatch, value: float) -> float: ...


@dataclass
class TieredConsumerLagBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingConsumerLagBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConsumerLagBatchAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ConsumerLagBatch, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class PercentConsumerLagBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagBatchEngine:
    """Runs the consumer lag batch steps in order and keeps a trace of each."""

    steps: list[ConsumerLagBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagBatch) -> float:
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

    def evaluate_all(self, items: list[ConsumerLagBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_batch_engine() -> ConsumerLagBatchEngine:
    return ConsumerLagBatchEngine(
        steps=[TieredConsumerLagBatchAdjuster(bounds=[4064.0, 4520.0], rates=[1.02, 1.07]), RoundingConsumerLagBatchAdjuster(step=0.1), ConsumerLagBatchAttemptsOffsetAdjuster(weight=1.94), PercentConsumerLagBatchAdjuster(percent=-1.7)],
        trace=[],
        floor=2.6,
        ceiling=20625.8,
    )


@dataclass
class ConsumerLagBatchView:
    """How screens and exports show a consumer lag batch."""

    code: str
    title_text: str
    category_text: str
    discount_text: str
    attempts: str
    unit: str
    ratio_text: str
    minimum: str
    status_label: str


def to_consumer_lag_batch_view(item: ConsumerLagBatch) -> ConsumerLagBatchView:
    return ConsumerLagBatchView(
        code=truncate(item.code, 40),
        title_text=item.title,
        category_text=truncate(item.category, 64),
        discount_text=format(item.discount, ".2f"),
        attempts=str(item.attempts),
        unit=truncate(item.unit, 40),
        ratio_text=format(item.ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_batch_views(items: list[ConsumerLagBatch]) -> list[ConsumerLagBatchView]:
    views: list[ConsumerLagBatchView] = []
    for item in items:
        views.append(to_consumer_lag_batch_view(item))
    return views


def sum_consumer_lag_batch_view(view: ConsumerLagBatchView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_attempts = int(view.attempts)
    parsed_ratio = float(view.ratio_text)
    return parsed_discount + float(parsed_attempts) + parsed_ratio


def merge_consumer_lag_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_consumer_lag_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def consumer_lag_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
