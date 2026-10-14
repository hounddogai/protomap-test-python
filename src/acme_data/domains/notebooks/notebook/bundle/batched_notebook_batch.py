"""Batched notebook batches: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.segment.adaptive_snapshot_tier import (
    normalize_adaptive_snapshot_tier_code,
)
from acme_data.domains.notebooks.snapshot.segment.primary_snapshot_mapping import PrimarySnapshotMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedNotebookBatchStatus(StrEnum):
    """Where a batched notebook batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedNotebookBatch:
    """A batched notebook batch as the notebook team keeps it."""

    code: str
    title: str
    description: str
    watermark: int
    null_ratio: float
    score: float
    reviewer: str
    status: BatchedNotebookBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedNotebookBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedNotebookBatchStatus) -> bool:
        match self.status:
            case BatchedNotebookBatchStatus.IDLE:
                return next_ == BatchedNotebookBatchStatus.READY
            case BatchedNotebookBatchStatus.WARMING:
                match next_:
                    case BatchedNotebookBatchStatus.READY | BatchedNotebookBatchStatus.DRAINING:
                        return True
                return False
            case BatchedNotebookBatchStatus.READY:
                return next_ == BatchedNotebookBatchStatus.DRAINING or next_ == BatchedNotebookBatchStatus.STOPPED
            case BatchedNotebookBatchStatus.DRAINING:
                match next_:
                    case BatchedNotebookBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedNotebookBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched notebook batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(self.score * self.null_ratio, 2)

    def copy(self) -> BatchedNotebookBatch:
        return BatchedNotebookBatch(
            code=self.code,
            title=self.title,
            description=self.description,
            watermark=self.watermark,
            null_ratio=self.null_ratio,
            score=self.score,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_notebook_batch(code: str, title: str) -> BatchedNotebookBatch:
    """Starts a batched notebook batch in status idle."""
    return BatchedNotebookBatch(
        code=code,
        title=title,
        description="",
        watermark=0,
        null_ratio=0.0,
        score=0.0,
        reviewer="",
        status=BatchedNotebookBatchStatus.IDLE,
    )


class BatchedNotebookBatchRule(Protocol):
    """A rule a batched notebook batch must pass. Check returns its problems, or none."""

    def check(self, item: BatchedNotebookBatch) -> list[str]: ...


@dataclass
class BatchedNotebookBatchRequiredReviewerRule:
    message: str

    def check(self, item: BatchedNotebookBatch) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedNotebookBatchRequiredTitleRule:
    message: str

    def check(self, item: BatchedNotebookBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedNotebookBatchRequiredCodeRule:
    message: str

    def check(self, item: BatchedNotebookBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedNotebookBatchTitleLengthRule:
    max_length: int

    def check(self, item: BatchedNotebookBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedNotebookBatchValidator:
    """Runs every rule of a batched notebook batch."""

    rules: list[BatchedNotebookBatchRule]

    def validate(self, item: BatchedNotebookBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedNotebookBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedNotebookBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_notebook_batch_validator() -> BatchedNotebookBatchValidator:
    return BatchedNotebookBatchValidator(
        rules=[BatchedNotebookBatchRequiredReviewerRule(message="batched notebook batch needs a value"), BatchedNotebookBatchRequiredTitleRule(message="batched notebook batch needs this field"), BatchedNotebookBatchRequiredCodeRule(message="batched notebook batch needs an entry"), BatchedNotebookBatchTitleLengthRule(max_length=255)],
    )


class BatchedNotebookBatchStore(Protocol):
    """Keeps batched notebook batches by code."""

    def find(self, code: str) -> BatchedNotebookBatch | None: ...

    def save(self, item: BatchedNotebookBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedNotebookBatch]: ...


@dataclass
class MemoryBatchedNotebookBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedNotebookBatch]
    order: list[str]

    def find(self, code: str) -> BatchedNotebookBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedNotebookBatch) -> None:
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

    def list(self) -> list[BatchedNotebookBatch]:
        out: list[BatchedNotebookBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_notebook_batch_store() -> BatchedNotebookBatchStore:
    return MemoryBatchedNotebookBatchStore(items={}, order=[])


@dataclass
class CachedBatchedNotebookBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedNotebookBatchStore
    entries: dict[str, BatchedNotebookBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedNotebookBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedNotebookBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedNotebookBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedNotebookBatch]:
        return self.inner.list()


def new_cached_batched_notebook_batch_store(
    inner: MemoryBatchedNotebookBatchStore,
    ttl: int,
    clock: Clock,
) -> BatchedNotebookBatchStore:
    return CachedBatchedNotebookBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedNotebookBatchQuery:
    """Selects batched notebook batches. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedNotebookBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedNotebookBatch]) -> list[BatchedNotebookBatch]:
        matched: list[BatchedNotebookBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_notebook_batches(
    store: BatchedNotebookBatchStore,
    query: BatchedNotebookBatchQuery,
) -> list[BatchedNotebookBatch]:
    return query.apply(store.list())


class BatchedNotebookBatchStep(Protocol):
    """One step of the batched notebook batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedNotebookBatch, value: float) -> float: ...


@dataclass
class RoundingBatchedNotebookBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedNotebookBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleBatchedNotebookBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BatchedNotebookBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedNotebookBatchNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: BatchedNotebookBatch, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TieredBatchedNotebookBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedNotebookBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBatchedNotebookBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedNotebookBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBatchedNotebookBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedNotebookBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedNotebookBatchEngine:
    """Runs the batched notebook batch steps in order and keeps a trace of each."""

    steps: list[BatchedNotebookBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedNotebookBatch) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[BatchedNotebookBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_notebook_batch_engine(flags: Registry) -> BatchedNotebookBatchEngine:
    return BatchedNotebookBatchEngine(
        steps=[RoundingBatchedNotebookBatchAdjuster(step=0.05), TitleBatchedNotebookBatchAdjuster(factors={"south": 0.96}), BatchedNotebookBatchNullRatioOffsetAdjuster(weight=0.48), TieredBatchedNotebookBatchAdjuster(bounds=[3064.0, 9154.0, 9170.0], rates=[0.91, 0.94, 0.86]), PercentBatchedNotebookBatchAdjuster(percent=7.2), FlaggedBatchedNotebookBatchAdjuster(flags=flags, flag="batched-notebook-batch-pending", percent=-5.0)],
        trace=[],
        floor=1.7,
        ceiling=64394.5,
    )


def probe_batched_notebook_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-notebook-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_notebook_batch_code(code: str) -> str:
    """Puts a batched notebook batch code in its canonical BNB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BNB-"):
        return clean
    return f"BNB-{clean.replace(' ', '-')}"


def merge_batched_notebook_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_notebook_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_snapshot_mappings_for_batch(items: list[PrimarySnapshotMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_batched_notebook_batches_from_mapping(items: list[PrimarySnapshotMapping]) -> list[BatchedNotebookBatch]:
    out: list[BatchedNotebookBatch] = []
    for item in items:
        derived = new_batched_notebook_batch(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_batched_notebook_batch(item: BatchedNotebookBatch) -> str:
    return normalize_adaptive_snapshot_tier_code(item.code)
