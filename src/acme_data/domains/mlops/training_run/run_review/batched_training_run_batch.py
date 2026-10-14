"""Batched training run batches: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedTrainingRunBatchStatus(StrEnum):
    """Where a batched training run batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedTrainingRunBatch:
    """A batched training run batch. Its code is unique within a tenant."""

    code: str
    label: str
    capacity: int
    ceiling: float
    updated_at: int
    quantity: int
    channel: str
    visible: bool
    reviewer: str
    status: BatchedTrainingRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTrainingRunBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedTrainingRunBatchStatus) -> bool:
        match self.status:
            case BatchedTrainingRunBatchStatus.PLANNED:
                return next_ == BatchedTrainingRunBatchStatus.SCHEDULED or next_ == BatchedTrainingRunBatchStatus.IN_PROGRESS
            case BatchedTrainingRunBatchStatus.SCHEDULED:
                match next_:
                    case BatchedTrainingRunBatchStatus.IN_PROGRESS:
                        return True
                return False
            case BatchedTrainingRunBatchStatus.IN_PROGRESS:
                return next_ == BatchedTrainingRunBatchStatus.COMPLETED
            case BatchedTrainingRunBatchStatus.COMPLETED:
                match next_:
                    case BatchedTrainingRunBatchStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedTrainingRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched training run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.quantity) + float(self.updated_at), 2)

    def copy(self) -> BatchedTrainingRunBatch:
        return BatchedTrainingRunBatch(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            ceiling=self.ceiling,
            updated_at=self.updated_at,
            quantity=self.quantity,
            channel=self.channel,
            visible=self.visible,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_training_run_batch(code: str, label: str) -> BatchedTrainingRunBatch:
    """Starts a batched training run batch in status planned."""
    return BatchedTrainingRunBatch(
        code=code,
        label=label,
        capacity=0,
        ceiling=0.0,
        updated_at=0,
        quantity=0,
        channel="",
        visible=False,
        reviewer="",
        status=BatchedTrainingRunBatchStatus.PLANNED,
    )


class BatchedTrainingRunBatchRule(Protocol):
    """A rule a batched training run batch must pass. Check returns its problems, or none."""

    def check(self, item: BatchedTrainingRunBatch) -> list[str]: ...


@dataclass
class BatchedTrainingRunBatchLabelLengthRule:
    max_length: int

    def check(self, item: BatchedTrainingRunBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTrainingRunBatchUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: BatchedTrainingRunBatch) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class BatchedTrainingRunBatchRequiredChannelRule:
    message: str

    def check(self, item: BatchedTrainingRunBatch) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTrainingRunBatchAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedTrainingRunBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class BatchedTrainingRunBatchReviewerLengthRule:
    max_length: int

    def check(self, item: BatchedTrainingRunBatch) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedTrainingRunBatchRequiredCodeRule:
    message: str

    def check(self, item: BatchedTrainingRunBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedTrainingRunBatchValidator:
    """Runs every rule of a batched training run batch."""

    rules: list[BatchedTrainingRunBatchRule]

    def validate(self, item: BatchedTrainingRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedTrainingRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedTrainingRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_training_run_batch_validator() -> BatchedTrainingRunBatchValidator:
    return BatchedTrainingRunBatchValidator(
        rules=[BatchedTrainingRunBatchLabelLengthRule(max_length=64), BatchedTrainingRunBatchUpdatedAtRangeRule(min=32, max=80), BatchedTrainingRunBatchRequiredChannelRule(message="batched training run batch needs this field"), BatchedTrainingRunBatchAllowedCodeRule(allowed=["primary"]), BatchedTrainingRunBatchReviewerLengthRule(max_length=1000), BatchedTrainingRunBatchRequiredCodeRule(message="batched training run batch needs an entry")],
    )


class BatchedTrainingRunBatchStore(Protocol):
    """Keeps batched training run batches by code."""

    def find(self, code: str) -> BatchedTrainingRunBatch | None: ...

    def save(self, item: BatchedTrainingRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTrainingRunBatch]: ...


@dataclass
class MemoryBatchedTrainingRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTrainingRunBatch]
    order: list[str]

    def find(self, code: str) -> BatchedTrainingRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTrainingRunBatch) -> None:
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

    def list(self) -> list[BatchedTrainingRunBatch]:
        out: list[BatchedTrainingRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_training_run_batch_store() -> BatchedTrainingRunBatchStore:
    return MemoryBatchedTrainingRunBatchStore(items={}, order=[])


@dataclass
class CachedBatchedTrainingRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTrainingRunBatchStore
    entries: dict[str, BatchedTrainingRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTrainingRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTrainingRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTrainingRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTrainingRunBatch]:
        return self.inner.list()


def new_cached_batched_training_run_batch_store(
    inner: MemoryBatchedTrainingRunBatchStore,
    ttl: int,
    clock: Clock,
) -> BatchedTrainingRunBatchStore:
    return CachedBatchedTrainingRunBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTrainingRunBatchQuery:
    """Selects batched training run batches. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTrainingRunBatch) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTrainingRunBatch]) -> list[BatchedTrainingRunBatch]:
        matched: list[BatchedTrainingRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_training_run_batches(
    store: BatchedTrainingRunBatchStore,
    query: BatchedTrainingRunBatchQuery,
) -> list[BatchedTrainingRunBatch]:
    return query.apply(store.list())


class BatchedTrainingRunBatchFactor(Protocol):
    """One step of the batched training run batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedTrainingRunBatch, value: float) -> float: ...


@dataclass
class MinimumBatchedTrainingRunBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedTrainingRunBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedTrainingRunBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedTrainingRunBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelBatchedTrainingRunBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: BatchedTrainingRunBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedTrainingRunBatchCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: BatchedTrainingRunBatch, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class BatchedTrainingRunBatchEngine:
    """Runs the batched training run batch steps in order and keeps a trace of each."""

    steps: list[BatchedTrainingRunBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedTrainingRunBatch) -> float:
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

    def evaluate_all(self, items: list[BatchedTrainingRunBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_training_run_batch_engine() -> BatchedTrainingRunBatchEngine:
    return BatchedTrainingRunBatchEngine(
        steps=[MinimumBatchedTrainingRunBatchAdjuster(minimum=27.8), CapBatchedTrainingRunBatchAdjuster(cap=37159.0), ChannelBatchedTrainingRunBatchAdjuster(factors={"south": 0.7, "west": 0.89}), BatchedTrainingRunBatchCeilingOffsetAdjuster(weight=0.69)],
        trace=[],
        floor=2.1,
        ceiling=12584.0,
    )


@dataclass
class BatchedTrainingRunBatchView:
    """How screens and exports show a batched training run batch."""

    code: str
    label_text: str
    capacity: str
    ceiling: str
    updated_at: str
    quantity_text: str
    channel: str
    visible: str
    reviewer: str
    status_label: str


def to_batched_training_run_batch_view(item: BatchedTrainingRunBatch) -> BatchedTrainingRunBatchView:
    return BatchedTrainingRunBatchView(
        code=item.code,
        label_text=item.label,
        capacity=str(item.capacity),
        ceiling=format(item.ceiling, ".2f"),
        updated_at=str(item.updated_at),
        quantity_text=str(item.quantity),
        channel=truncate(item.channel, 40),
        visible=f"{item.visible}",
        reviewer=truncate(item.reviewer, 40),
        status_label=f"{item.status}".upper(),
    )


def to_batched_training_run_batch_views(items: list[BatchedTrainingRunBatch]) -> list[BatchedTrainingRunBatchView]:
    views: list[BatchedTrainingRunBatchView] = []
    for item in items:
        views.append(to_batched_training_run_batch_view(item))
    return views


def sum_batched_training_run_batch_view(view: BatchedTrainingRunBatchView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_ceiling = float(view.ceiling)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_capacity) + parsed_ceiling + float(parsed_updated_at)


@dataclass
class BatchedTrainingRunBatchReport:
    """Totals of batched training run batches by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_training_run_batch_report(
    title: str,
    items: list[BatchedTrainingRunBatch],
    clock: Clock,
) -> BatchedTrainingRunBatchReport:
    groups: dict[str, list[BatchedTrainingRunBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedTrainingRunBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return BatchedTrainingRunBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_training_run_batch_code(code: str) -> str:
    """Puts a batched training run batch code in its canonical BTRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BTRB-"):
        return clean
    return f"BTRB-{clean.replace(' ', '-')}"


def batched_training_run_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47672.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47672.0:
            break
        spent += amount
        accepted += 1
    return accepted
