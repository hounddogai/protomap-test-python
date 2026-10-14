"""Batched evaluation batches: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedEvaluationBatchStatus(StrEnum):
    """Where a batched evaluation batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedEvaluationBatch:
    """The record of a batched evaluation batch and its current status."""

    code: str
    label: str
    created_at: int
    unit: str
    pinned: bool
    amount: float
    budget: float
    notes: str
    job_id: str
    floor_value: float
    accuracy: float
    status: BatchedEvaluationBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedEvaluationBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedEvaluationBatchStatus) -> bool:
        match self.status:
            case BatchedEvaluationBatchStatus.DRAFT:
                match next_:
                    case BatchedEvaluationBatchStatus.SUSPENDED:
                        return True
                return False
            case BatchedEvaluationBatchStatus.PENDING:
                return next_ == BatchedEvaluationBatchStatus.ACTIVE or next_ == BatchedEvaluationBatchStatus.SUSPENDED
            case BatchedEvaluationBatchStatus.ACTIVE:
                match next_:
                    case BatchedEvaluationBatchStatus.CLOSED:
                        return True
                return False
            case BatchedEvaluationBatchStatus.SUSPENDED:
                match next_:
                    case BatchedEvaluationBatchStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedEvaluationBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched evaluation batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(self.budget - float(self.created_at), 2)

    def copy(self) -> BatchedEvaluationBatch:
        return BatchedEvaluationBatch(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            unit=self.unit,
            pinned=self.pinned,
            amount=self.amount,
            budget=self.budget,
            notes=self.notes,
            job_id=self.job_id,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_evaluation_batch(code: str, label: str) -> BatchedEvaluationBatch:
    """Starts a batched evaluation batch in status draft."""
    return BatchedEvaluationBatch(
        code=code,
        label=label,
        created_at=0,
        unit="",
        pinned=False,
        amount=0.0,
        budget=0.0,
        notes="",
        job_id="",
        floor_value=0.0,
        accuracy=0.0,
        status=BatchedEvaluationBatchStatus.DRAFT,
    )


class BatchedEvaluationBatchRule(Protocol):
    """A rule a batched evaluation batch must pass. Check returns its problems, or none."""

    def check(self, item: BatchedEvaluationBatch) -> list[str]: ...


@dataclass
class BatchedEvaluationBatchRequiredUnitRule:
    message: str

    def check(self, item: BatchedEvaluationBatch) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedEvaluationBatchCodePrefixRule:
    prefix: str

    def check(self, item: BatchedEvaluationBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedEvaluationBatchBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedEvaluationBatch) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedEvaluationBatchRequiredLabelRule:
    message: str

    def check(self, item: BatchedEvaluationBatch) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedEvaluationBatchValidator:
    """Runs every rule of a batched evaluation batch."""

    rules: list[BatchedEvaluationBatchRule]

    def validate(self, item: BatchedEvaluationBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedEvaluationBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedEvaluationBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_evaluation_batch_validator() -> BatchedEvaluationBatchValidator:
    return BatchedEvaluationBatchValidator(
        rules=[BatchedEvaluationBatchRequiredUnitRule(message="batched evaluation batch needs an entry"), BatchedEvaluationBatchCodePrefixRule(prefix="REF"), BatchedEvaluationBatchBudgetRangeRule(min=2.8, max=3739.0), BatchedEvaluationBatchRequiredLabelRule(message="batched evaluation batch needs an entry")],
    )


class BatchedEvaluationBatchStore(Protocol):
    """Keeps batched evaluation batches by code."""

    def find(self, code: str) -> BatchedEvaluationBatch | None: ...

    def save(self, item: BatchedEvaluationBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedEvaluationBatch]: ...


@dataclass
class MemoryBatchedEvaluationBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedEvaluationBatch]
    order: list[str]

    def find(self, code: str) -> BatchedEvaluationBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedEvaluationBatch) -> None:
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

    def list(self) -> list[BatchedEvaluationBatch]:
        out: list[BatchedEvaluationBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_evaluation_batch_store() -> BatchedEvaluationBatchStore:
    return MemoryBatchedEvaluationBatchStore(items={}, order=[])


@dataclass
class CachedBatchedEvaluationBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedEvaluationBatchStore
    entries: dict[str, BatchedEvaluationBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedEvaluationBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedEvaluationBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedEvaluationBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedEvaluationBatch]:
        return self.inner.list()


def new_cached_batched_evaluation_batch_store(
    inner: MemoryBatchedEvaluationBatchStore,
    ttl: int,
    clock: Clock,
) -> BatchedEvaluationBatchStore:
    return CachedBatchedEvaluationBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedEvaluationBatchQuery:
    """Selects batched evaluation batches. Empty fields match all."""

    unit: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedEvaluationBatch) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedEvaluationBatch]) -> list[BatchedEvaluationBatch]:
        matched: list[BatchedEvaluationBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_evaluation_batches(
    store: BatchedEvaluationBatchStore,
    query: BatchedEvaluationBatchQuery,
) -> list[BatchedEvaluationBatch]:
    return query.apply(store.list())


class BatchedEvaluationBatchFactor(Protocol):
    """One step of the batched evaluation batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedEvaluationBatch, value: float) -> float: ...


@dataclass
class PercentBatchedEvaluationBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedEvaluationBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedEvaluationBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedEvaluationBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapBatchedEvaluationBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedEvaluationBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitBatchedEvaluationBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: BatchedEvaluationBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedEvaluationBatchEngine:
    """Runs the batched evaluation batch steps in order and keeps a trace of each."""

    steps: list[BatchedEvaluationBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedEvaluationBatch) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedEvaluationBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_evaluation_batch_engine() -> BatchedEvaluationBatchEngine:
    return BatchedEvaluationBatchEngine(
        steps=[PercentBatchedEvaluationBatchAdjuster(percent=-23.4), TieredBatchedEvaluationBatchAdjuster(bounds=[169.0, 4243.0, 6807.0], rates=[1.2, 0.98, 0.88]), CapBatchedEvaluationBatchAdjuster(cap=26929.0), UnitBatchedEvaluationBatchAdjuster(factors={"central": 1.37, "west": 1.35})],
        trace=[],
        floor=1.0,
        ceiling=21215.5,
    )


@dataclass
class BatchedEvaluationBatchReport:
    """Totals of batched evaluation batches by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_batched_evaluation_batch_report(
    title: str,
    items: list[BatchedEvaluationBatch],
    clock: Clock,
) -> BatchedEvaluationBatchReport:
    groups: dict[str, list[BatchedEvaluationBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedEvaluationBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return BatchedEvaluationBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedEvaluationBatchCoordinator:
    """Moves batched evaluation batches through their life cycle and keeps a journal of what it did."""

    store: BatchedEvaluationBatchStore
    validator: BatchedEvaluationBatchValidator
    clock: Clock
    journal: list[str]
    engine: BatchedEvaluationBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedEvaluationBatchStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedEvaluationBatchStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched evaluation batch {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_batched_evaluation_batch_coordinator(
    store: BatchedEvaluationBatchStore,
    clock: Clock,
) -> BatchedEvaluationBatchCoordinator:
    return BatchedEvaluationBatchCoordinator(
        store=store,
        validator=default_batched_evaluation_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_evaluation_batch_engine(),
    )


def normalize_batched_evaluation_batch_code(code: str) -> str:
    """Puts a batched evaluation batch code in its canonical BEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BEB-"):
        return clean
    return f"BEB-{clean.replace(' ', '-')}"


def batched_evaluation_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98045.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98045.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_evaluation_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_evaluation_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
