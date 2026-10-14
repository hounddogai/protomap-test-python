"""Training run batches: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TrainingRunBatchStatus(StrEnum):
    """Where a training run batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TrainingRunBatch:
    """One training run batch, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    tags: list[str]
    source: str
    limit: int
    threshold: float
    accuracy: float
    status: TrainingRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TrainingRunBatchStatus) -> bool:
        match self.status:
            case TrainingRunBatchStatus.PROPOSED:
                return next_ == TrainingRunBatchStatus.APPROVED or next_ == TrainingRunBatchStatus.WITHDRAWN
            case TrainingRunBatchStatus.APPROVED:
                return next_ == TrainingRunBatchStatus.REJECTED
            case TrainingRunBatchStatus.REJECTED:
                match next_:
                    case TrainingRunBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(self.threshold - float(self.row_count), 2)

    def copy(self) -> TrainingRunBatch:
        return TrainingRunBatch(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            tags=self.tags,
            source=self.source,
            limit=self.limit,
            threshold=self.threshold,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_training_run_batch(code: str, title: str) -> TrainingRunBatch:
    """Starts a training run batch in status proposed."""
    return TrainingRunBatch(
        code=code,
        title=title,
        row_count=0,
        tags=[],
        source="",
        limit=0,
        threshold=0.0,
        accuracy=0.0,
        status=TrainingRunBatchStatus.PROPOSED,
    )


class TrainingRunBatchStore(Protocol):
    """Keeps training run batches by code."""

    def find(self, code: str) -> TrainingRunBatch | None: ...

    def save(self, item: TrainingRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunBatch]: ...


@dataclass
class MemoryTrainingRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunBatch]
    order: list[str]

    def find(self, code: str) -> TrainingRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunBatch) -> None:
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

    def list(self) -> list[TrainingRunBatch]:
        out: list[TrainingRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_batch_store() -> TrainingRunBatchStore:
    return MemoryTrainingRunBatchStore(items={}, order=[])


@dataclass
class CachedTrainingRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunBatchStore
    entries: dict[str, TrainingRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunBatch]:
        return self.inner.list()


def new_cached_training_run_batch_store(
    inner: MemoryTrainingRunBatchStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunBatchStore:
    return CachedTrainingRunBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunBatchQuery:
    """Selects training run batches. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunBatch) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunBatch]) -> list[TrainingRunBatch]:
        matched: list[TrainingRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_batches(store: TrainingRunBatchStore, query: TrainingRunBatchQuery) -> list[TrainingRunBatch]:
    return query.apply(store.list())


class TrainingRunBatchModifier(Protocol):
    """One step of the training run batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunBatch, value: float) -> float: ...


@dataclass
class TrainingRunBatchLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: TrainingRunBatch, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class MinimumTrainingRunBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingTrainingRunBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceTrainingRunBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TrainingRunBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TrainingRunBatchEngine:
    """Runs the training run batch steps in order and keeps a trace of each."""

    steps: list[TrainingRunBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TrainingRunBatch) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[TrainingRunBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_training_run_batch_engine() -> TrainingRunBatchEngine:
    return TrainingRunBatchEngine(
        steps=[TrainingRunBatchLimitOffsetAdjuster(weight=1.72), MinimumTrainingRunBatchAdjuster(minimum=31.4), RoundingTrainingRunBatchAdjuster(step=5.0), SourceTrainingRunBatchAdjuster(factors={"east": 0.97, "north": 1.37, "central": 0.95})],
        trace=[],
        floor=4.6,
        ceiling=69265.0,
    )


@dataclass
class TrainingRunBatchView:
    """How screens and exports show a training run batch."""

    code: str
    title: str
    row_count_text: str
    source: str
    limit: str
    threshold_text: str
    accuracy: str
    status_label: str


def to_training_run_batch_view(item: TrainingRunBatch) -> TrainingRunBatchView:
    return TrainingRunBatchView(
        code=truncate(item.code, 64),
        title=item.title,
        row_count_text=str(item.row_count),
        source=item.source,
        limit=str(item.limit),
        threshold_text=format(item.threshold, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_batch_views(items: list[TrainingRunBatch]) -> list[TrainingRunBatchView]:
    views: list[TrainingRunBatchView] = []
    for item in items:
        views.append(to_training_run_batch_view(item))
    return views


def sum_training_run_batch_view(view: TrainingRunBatchView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_limit = int(view.limit)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_row_count) + float(parsed_limit) + parsed_threshold


def training_run_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_training_run_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
