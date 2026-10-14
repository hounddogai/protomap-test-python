"""Scheduled snapshot allocations: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledSnapshotAllocationStatus(StrEnum):
    """Where a scheduled snapshot allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledSnapshotAllocation:
    """The record of a scheduled snapshot allocation and its current status."""

    code: str
    title: str
    grace_days: int
    revision: int
    created_at: int
    category: str
    reviewer: str
    sequence: int
    bytes_scanned: int
    column: str
    floor_value: float
    status: ScheduledSnapshotAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSnapshotAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSnapshotAllocationStatus) -> bool:
        match self.status:
            case ScheduledSnapshotAllocationStatus.DRAFT:
                match next_:
                    case ScheduledSnapshotAllocationStatus.PENDING:
                        return True
                return False
            case ScheduledSnapshotAllocationStatus.PENDING:
                match next_:
                    case ScheduledSnapshotAllocationStatus.SUSPENDED | ScheduledSnapshotAllocationStatus.CLOSED:
                        return True
                return False
            case ScheduledSnapshotAllocationStatus.ACTIVE:
                return next_ == ScheduledSnapshotAllocationStatus.SUSPENDED or next_ == ScheduledSnapshotAllocationStatus.CLOSED
            case ScheduledSnapshotAllocationStatus.SUSPENDED:
                return next_ == ScheduledSnapshotAllocationStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledSnapshotAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled snapshot allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'scheduled snapshot allocation'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.floor_value - float(self.revision), 2)

    def copy(self) -> ScheduledSnapshotAllocation:
        return ScheduledSnapshotAllocation(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            revision=self.revision,
            created_at=self.created_at,
            category=self.category,
            reviewer=self.reviewer,
            sequence=self.sequence,
            bytes_scanned=self.bytes_scanned,
            column=self.column,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_snapshot_allocation(code: str, title: str) -> ScheduledSnapshotAllocation:
    """Starts a scheduled snapshot allocation in status draft."""
    return ScheduledSnapshotAllocation(
        code=code,
        title=title,
        grace_days=0,
        revision=0,
        created_at=0,
        category="",
        reviewer="",
        sequence=0,
        bytes_scanned=0,
        column="",
        floor_value=0.0,
        status=ScheduledSnapshotAllocationStatus.DRAFT,
    )


class ScheduledSnapshotAllocationRule(Protocol):
    """A rule a scheduled snapshot allocation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSnapshotAllocation) -> list[str]: ...


@dataclass
class ScheduledSnapshotAllocationCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledSnapshotAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSnapshotAllocationCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledSnapshotAllocation) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledSnapshotAllocationRequiredCategoryRule:
    message: str

    def check(self, item: ScheduledSnapshotAllocation) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSnapshotAllocationValidator:
    """Runs every rule of a scheduled snapshot allocation."""

    rules: list[ScheduledSnapshotAllocationRule]

    def validate(self, item: ScheduledSnapshotAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSnapshotAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSnapshotAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_snapshot_allocation_validator() -> ScheduledSnapshotAllocationValidator:
    return ScheduledSnapshotAllocationValidator(
        rules=[ScheduledSnapshotAllocationCodeLengthRule(max_length=255), ScheduledSnapshotAllocationCreatedAtRangeRule(min=64, max=120), ScheduledSnapshotAllocationRequiredCategoryRule(message="scheduled snapshot allocation needs a value")],
    )


class ScheduledSnapshotAllocationStore(Protocol):
    """Keeps scheduled snapshot allocations by code."""

    def find(self, code: str) -> ScheduledSnapshotAllocation | None: ...

    def save(self, item: ScheduledSnapshotAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSnapshotAllocation]: ...


@dataclass
class MemoryScheduledSnapshotAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSnapshotAllocation]
    order: list[str]

    def find(self, code: str) -> ScheduledSnapshotAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSnapshotAllocation) -> None:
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

    def list(self) -> list[ScheduledSnapshotAllocation]:
        out: list[ScheduledSnapshotAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_snapshot_allocation_store() -> ScheduledSnapshotAllocationStore:
    return MemoryScheduledSnapshotAllocationStore(items={}, order=[])


@dataclass
class CachedScheduledSnapshotAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSnapshotAllocationStore
    entries: dict[str, ScheduledSnapshotAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSnapshotAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSnapshotAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSnapshotAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSnapshotAllocation]:
        return self.inner.list()


def new_cached_scheduled_snapshot_allocation_store(
    inner: MemoryScheduledSnapshotAllocationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSnapshotAllocationStore:
    return CachedScheduledSnapshotAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSnapshotAllocationQuery:
    """Selects scheduled snapshot allocations. Empty fields match all."""

    category: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSnapshotAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSnapshotAllocation]) -> list[ScheduledSnapshotAllocation]:
        matched: list[ScheduledSnapshotAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_snapshot_allocations(
    store: ScheduledSnapshotAllocationStore,
    query: ScheduledSnapshotAllocationQuery,
) -> list[ScheduledSnapshotAllocation]:
    return query.apply(store.list())


class ScheduledSnapshotAllocationStep(Protocol):
    """One step of the scheduled snapshot allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSnapshotAllocation, value: float) -> float: ...


@dataclass
class ScheduledSnapshotAllocationBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ScheduledSnapshotAllocation, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CategoryScheduledSnapshotAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ScheduledSnapshotAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledSnapshotAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledSnapshotAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledSnapshotAllocationEngine:
    """Runs the scheduled snapshot allocation steps in order and keeps a trace of each."""

    steps: list[ScheduledSnapshotAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledSnapshotAllocation) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[ScheduledSnapshotAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_snapshot_allocation_engine() -> ScheduledSnapshotAllocationEngine:
    return ScheduledSnapshotAllocationEngine(
        steps=[ScheduledSnapshotAllocationBytesScannedOffsetAdjuster(weight=1.66), CategoryScheduledSnapshotAllocationAdjuster(factors={"south": 1.32, "north": 1.07, "online": 1.09}), CapScheduledSnapshotAllocationAdjuster(cap=43039.0)],
        trace=[],
        floor=0.9,
        ceiling=42381.3,
    )


@dataclass
class ScheduledSnapshotAllocationDesk:
    """Moves scheduled snapshot allocations through their life cycle and keeps a journal of what it did."""

    store: ScheduledSnapshotAllocationStore
    validator: ScheduledSnapshotAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSnapshotAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSnapshotAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSnapshotAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled snapshot allocation {code} not found")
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


def new_scheduled_snapshot_allocation_desk(
    store: ScheduledSnapshotAllocationStore,
    clock: Clock,
) -> ScheduledSnapshotAllocationDesk:
    return ScheduledSnapshotAllocationDesk(
        store=store,
        validator=default_scheduled_snapshot_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_snapshot_allocation_engine(),
    )


def scheduled_snapshot_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56001.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56001.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_snapshot_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_snapshot_allocation(score: float) -> str:
    """Names the band a scheduled snapshot allocation score falls in."""
    if score < 12.5:
        return "medium"
    if score < 24.9:
        return "minimal"
    if score < 87.7:
        return "high"
    return "critical"
