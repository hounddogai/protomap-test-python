"""Measure allocations: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class MeasureAllocationStatus(StrEnum):
    """Where a measure allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MeasureAllocation:
    """A measure allocation as the measure team keeps it."""

    code: str
    title: str
    label: str
    accuracy: float
    minimum: float
    unit: str
    limit: int
    batch_size: int
    revision: int
    row_count: int
    schema_version: int
    status: MeasureAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MeasureAllocationStatus) -> bool:
        match self.status:
            case MeasureAllocationStatus.NEW:
                match next_:
                    case MeasureAllocationStatus.DONE | MeasureAllocationStatus.FAILED:
                        return True
                return False
            case MeasureAllocationStatus.QUEUED:
                return next_ == MeasureAllocationStatus.DONE
            case MeasureAllocationStatus.RUNNING:
                match next_:
                    case MeasureAllocationStatus.DONE:
                        return True
                return False
            case MeasureAllocationStatus.DONE:
                match next_:
                    case MeasureAllocationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'measure allocation'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.schema_version) + float(self.row_count), 2)

    def copy(self) -> MeasureAllocation:
        return MeasureAllocation(
            code=self.code,
            title=self.title,
            label=self.label,
            accuracy=self.accuracy,
            minimum=self.minimum,
            unit=self.unit,
            limit=self.limit,
            batch_size=self.batch_size,
            revision=self.revision,
            row_count=self.row_count,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_measure_allocation(code: str, title: str) -> MeasureAllocation:
    """Starts a measure allocation in status new."""
    return MeasureAllocation(
        code=code,
        title=title,
        label="",
        accuracy=0.0,
        minimum=0.0,
        unit="",
        limit=0,
        batch_size=0,
        revision=0,
        row_count=0,
        schema_version=0,
        status=MeasureAllocationStatus.NEW,
    )


class MeasureAllocationRule(Protocol):
    """A rule a measure allocation must pass. Check returns its problems, or none."""

    def check(self, item: MeasureAllocation) -> list[str]: ...


@dataclass
class MeasureAllocationRequiredTitleRule:
    message: str

    def check(self, item: MeasureAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureAllocationCodeLengthRule:
    max_length: int

    def check(self, item: MeasureAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureAllocationLabelLengthRule:
    max_length: int

    def check(self, item: MeasureAllocation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureAllocationValidator:
    """Runs every rule of a measure allocation."""

    rules: list[MeasureAllocationRule]

    def validate(self, item: MeasureAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_allocation_validator() -> MeasureAllocationValidator:
    return MeasureAllocationValidator(
        rules=[MeasureAllocationRequiredTitleRule(message="measure allocation needs this field"), MeasureAllocationCodeLengthRule(max_length=32), MeasureAllocationLabelLengthRule(max_length=80)],
    )


class MeasureAllocationStore(Protocol):
    """Keeps measure allocations by code."""

    def find(self, code: str) -> MeasureAllocation | None: ...

    def save(self, item: MeasureAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureAllocation]: ...


@dataclass
class MemoryMeasureAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureAllocation]
    order: list[str]

    def find(self, code: str) -> MeasureAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureAllocation) -> None:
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

    def list(self) -> list[MeasureAllocation]:
        out: list[MeasureAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_allocation_store() -> MeasureAllocationStore:
    return MemoryMeasureAllocationStore(items={}, order=[])


@dataclass
class CachedMeasureAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureAllocationStore
    entries: dict[str, MeasureAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureAllocation]:
        return self.inner.list()


def new_cached_measure_allocation_store(
    inner: MemoryMeasureAllocationStore,
    ttl: int,
    clock: Clock,
) -> MeasureAllocationStore:
    return CachedMeasureAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureAllocationQuery:
    """Selects measure allocations. Empty fields match all."""

    unit: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureAllocation]) -> list[MeasureAllocation]:
        matched: list[MeasureAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_allocations(
    store: MeasureAllocationStore,
    query: MeasureAllocationQuery,
) -> list[MeasureAllocation]:
    return query.apply(store.list())


class MeasureAllocationModifier(Protocol):
    """One step of the measure allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureAllocation, value: float) -> float: ...


@dataclass
class RoundingMeasureAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumMeasureAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapMeasureAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MeasureAllocationEngine:
    """Runs the measure allocation steps in order and keeps a trace of each."""

    steps: list[MeasureAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureAllocation) -> float:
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

    def evaluate_all(self, items: list[MeasureAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_allocation_engine() -> MeasureAllocationEngine:
    return MeasureAllocationEngine(
        steps=[RoundingMeasureAllocationAdjuster(step=0.1), MinimumMeasureAllocationAdjuster(minimum=2.6), CapMeasureAllocationAdjuster(cap=42456.0)],
        trace=[],
        floor=2.6,
        ceiling=82829.5,
    )


def measure_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_measure_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def measure_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def measure_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
