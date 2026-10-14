"""Batched budget batches: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class BatchedBudgetBatchStatus(StrEnum):
    """Where a batched budget batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedBudgetBatch:
    """The record of a batched budget batch and its current status."""

    code: str
    label: str
    reviewer: str
    floor_value: float
    attributes: dict[str, str]
    drift: float
    column: str
    checksum: str
    status: BatchedBudgetBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedBudgetBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedBudgetBatchStatus) -> bool:
        match self.status:
            case BatchedBudgetBatchStatus.IDLE:
                return next_ == BatchedBudgetBatchStatus.READY or next_ == BatchedBudgetBatchStatus.STOPPED
            case BatchedBudgetBatchStatus.WARMING:
                match next_:
                    case BatchedBudgetBatchStatus.READY | BatchedBudgetBatchStatus.STOPPED:
                        return True
                return False
            case BatchedBudgetBatchStatus.READY:
                return next_ == BatchedBudgetBatchStatus.DRAINING or next_ == BatchedBudgetBatchStatus.STOPPED
            case BatchedBudgetBatchStatus.DRAINING:
                return next_ == BatchedBudgetBatchStatus.STOPPED
        return False

    def move_to(self, next_: BatchedBudgetBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched budget batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(self.drift - self.floor_value, 2)

    def copy(self) -> BatchedBudgetBatch:
        return BatchedBudgetBatch(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            floor_value=self.floor_value,
            attributes=self.attributes,
            drift=self.drift,
            column=self.column,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_budget_batch(code: str, label: str) -> BatchedBudgetBatch:
    """Starts a batched budget batch in status idle."""
    return BatchedBudgetBatch(
        code=code,
        label=label,
        reviewer="",
        floor_value=0.0,
        attributes={},
        drift=0.0,
        column="",
        checksum="",
        status=BatchedBudgetBatchStatus.IDLE,
    )


class BatchedBudgetBatchRule(Protocol):
    """A rule a batched budget batch must pass. Check returns its problems, or none."""

    def check(self, item: BatchedBudgetBatch) -> list[str]: ...


@dataclass
class BatchedBudgetBatchRequiredLabelRule:
    message: str

    def check(self, item: BatchedBudgetBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedBudgetBatchCodePrefixRule:
    prefix: str

    def check(self, item: BatchedBudgetBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedBudgetBatchDriftRangeRule:
    min: float
    max: float

    def check(self, item: BatchedBudgetBatch) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class BatchedBudgetBatchCodeLengthRule:
    max_length: int

    def check(self, item: BatchedBudgetBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedBudgetBatchReviewerLengthRule:
    max_length: int

    def check(self, item: BatchedBudgetBatch) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedBudgetBatchValidator:
    """Runs every rule of a batched budget batch."""

    rules: list[BatchedBudgetBatchRule]

    def validate(self, item: BatchedBudgetBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedBudgetBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedBudgetBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_budget_batch_validator() -> BatchedBudgetBatchValidator:
    return BatchedBudgetBatchValidator(
        rules=[BatchedBudgetBatchRequiredLabelRule(message="batched budget batch needs this field"), BatchedBudgetBatchCodePrefixRule(prefix="ACM"), BatchedBudgetBatchDriftRangeRule(min=8.7, max=3959.4), BatchedBudgetBatchCodeLengthRule(max_length=16), BatchedBudgetBatchReviewerLengthRule(max_length=3600)],
    )


class BatchedBudgetBatchStore(Protocol):
    """Keeps batched budget batches by code."""

    def find(self, code: str) -> BatchedBudgetBatch | None: ...

    def save(self, item: BatchedBudgetBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedBudgetBatch]: ...


@dataclass
class MemoryBatchedBudgetBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedBudgetBatch]
    order: list[str]

    def find(self, code: str) -> BatchedBudgetBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedBudgetBatch) -> None:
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

    def list(self) -> list[BatchedBudgetBatch]:
        out: list[BatchedBudgetBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_budget_batch_store() -> BatchedBudgetBatchStore:
    return MemoryBatchedBudgetBatchStore(items={}, order=[])


@dataclass
class CachedBatchedBudgetBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedBudgetBatchStore
    entries: dict[str, BatchedBudgetBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedBudgetBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedBudgetBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedBudgetBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedBudgetBatch]:
        return self.inner.list()


def new_cached_batched_budget_batch_store(
    inner: MemoryBatchedBudgetBatchStore,
    ttl: int,
    clock: Clock,
) -> BatchedBudgetBatchStore:
    return CachedBatchedBudgetBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedBudgetBatchQuery:
    """Selects batched budget batches. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedBudgetBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedBudgetBatch]) -> list[BatchedBudgetBatch]:
        matched: list[BatchedBudgetBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_budget_batches(
    store: BatchedBudgetBatchStore,
    query: BatchedBudgetBatchQuery,
) -> list[BatchedBudgetBatch]:
    return query.apply(store.list())


class BatchedBudgetBatchFactor(Protocol):
    """One step of the batched budget batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedBudgetBatch, value: float) -> float: ...


@dataclass
class BatchedBudgetBatchFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: BatchedBudgetBatch, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CapBatchedBudgetBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedBudgetBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelBatchedBudgetBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedBudgetBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedBudgetBatchEngine:
    """Runs the batched budget batch steps in order and keeps a trace of each."""

    steps: list[BatchedBudgetBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedBudgetBatch) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[BatchedBudgetBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_budget_batch_engine() -> BatchedBudgetBatchEngine:
    return BatchedBudgetBatchEngine(
        steps=[BatchedBudgetBatchFloorValueOffsetAdjuster(weight=1.14), CapBatchedBudgetBatchAdjuster(cap=44155.0), LabelBatchedBudgetBatchAdjuster(factors={"south": 1.34})],
        trace=[],
        floor=4.8,
        ceiling=25224.2,
    )


@dataclass
class BatchedBudgetBatchView:
    """How screens and exports show a batched budget batch."""

    code: str
    label: str
    reviewer_text: str
    floor_value: str
    drift_text: str
    column_text: str
    checksum: str
    status_label: str


def to_batched_budget_batch_view(item: BatchedBudgetBatch) -> BatchedBudgetBatchView:
    return BatchedBudgetBatchView(
        code=item.code,
        label=item.label,
        reviewer_text=item.reviewer,
        floor_value=format(item.floor_value, ".2f"),
        drift_text=format(item.drift, ".2f"),
        column_text=item.column,
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_batched_budget_batch_views(items: list[BatchedBudgetBatch]) -> list[BatchedBudgetBatchView]:
    views: list[BatchedBudgetBatchView] = []
    for item in items:
        views.append(to_batched_budget_batch_view(item))
    return views


def sum_batched_budget_batch_view(view: BatchedBudgetBatchView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_drift = float(view.drift_text)
    return parsed_floor_value + parsed_drift


@dataclass
class BatchedBudgetBatchDesk:
    """Moves batched budget batches through their life cycle and keeps a journal of what it did."""

    store: BatchedBudgetBatchStore
    validator: BatchedBudgetBatchValidator
    clock: Clock
    journal: list[str]
    engine: BatchedBudgetBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched budget batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedBudgetBatchStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched budget batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedBudgetBatchStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched budget batch {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_budget_batch_desk(store: BatchedBudgetBatchStore, clock: Clock) -> BatchedBudgetBatchDesk:
    return BatchedBudgetBatchDesk(
        store=store,
        validator=default_batched_budget_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_budget_batch_engine(),
    )


def batched_budget_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def batched_budget_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_budget_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def batched_budget_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68924.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68924.0:
            break
        spent += amount
        accepted += 1
    return accepted
