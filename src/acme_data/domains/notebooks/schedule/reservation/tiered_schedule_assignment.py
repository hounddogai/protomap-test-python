"""Tiered schedule assignments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredScheduleAssignmentStatus(StrEnum):
    """Where a tiered schedule assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredScheduleAssignment:
    """A tiered schedule assignment. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    column: str
    dataset_id: str
    updated_at: int
    capacity: int
    status: TieredScheduleAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredScheduleAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredScheduleAssignmentStatus) -> bool:
        match self.status:
            case TieredScheduleAssignmentStatus.PLANNED:
                match next_:
                    case TieredScheduleAssignmentStatus.COMPLETED:
                        return True
                return False
            case TieredScheduleAssignmentStatus.SCHEDULED:
                return next_ == TieredScheduleAssignmentStatus.IN_PROGRESS
            case TieredScheduleAssignmentStatus.IN_PROGRESS:
                match next_:
                    case TieredScheduleAssignmentStatus.COMPLETED | TieredScheduleAssignmentStatus.CANCELLED:
                        return True
                return False
            case TieredScheduleAssignmentStatus.COMPLETED:
                match next_:
                    case TieredScheduleAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredScheduleAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schedule assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(float(self.updated_at) + float(self.capacity), 2)

    def copy(self) -> TieredScheduleAssignment:
        return TieredScheduleAssignment(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            column=self.column,
            dataset_id=self.dataset_id,
            updated_at=self.updated_at,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_schedule_assignment(code: str, label: str) -> TieredScheduleAssignment:
    """Starts a tiered schedule assignment in status planned."""
    return TieredScheduleAssignment(
        code=code,
        label=label,
        freshness_hours=0,
        column="",
        dataset_id="",
        updated_at=0,
        capacity=0,
        status=TieredScheduleAssignmentStatus.PLANNED,
    )


class TieredScheduleAssignmentRule(Protocol):
    """A rule a tiered schedule assignment must pass. Check returns its problems, or none."""

    def check(self, item: TieredScheduleAssignment) -> list[str]: ...


@dataclass
class TieredScheduleAssignmentDatasetIdLengthRule:
    max_length: int

    def check(self, item: TieredScheduleAssignment) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleAssignmentRequiredDatasetIdRule:
    message: str

    def check(self, item: TieredScheduleAssignment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleAssignmentRequiredColumnRule:
    message: str

    def check(self, item: TieredScheduleAssignment) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredScheduleAssignmentColumnLengthRule:
    max_length: int

    def check(self, item: TieredScheduleAssignment) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredScheduleAssignmentValidator:
    """Runs every rule of a tiered schedule assignment."""

    rules: list[TieredScheduleAssignmentRule]

    def validate(self, item: TieredScheduleAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredScheduleAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredScheduleAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schedule_assignment_validator() -> TieredScheduleAssignmentValidator:
    return TieredScheduleAssignmentValidator(
        rules=[TieredScheduleAssignmentDatasetIdLengthRule(max_length=120), TieredScheduleAssignmentRequiredDatasetIdRule(message="tiered schedule assignment needs an entry"), TieredScheduleAssignmentRequiredColumnRule(message="tiered schedule assignment needs a value"), TieredScheduleAssignmentColumnLengthRule(max_length=80)],
    )


class TieredScheduleAssignmentStore(Protocol):
    """Keeps tiered schedule assignments by code."""

    def find(self, code: str) -> TieredScheduleAssignment | None: ...

    def save(self, item: TieredScheduleAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredScheduleAssignment]: ...


@dataclass
class MemoryTieredScheduleAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredScheduleAssignment]
    order: list[str]

    def find(self, code: str) -> TieredScheduleAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredScheduleAssignment) -> None:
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

    def list(self) -> list[TieredScheduleAssignment]:
        out: list[TieredScheduleAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schedule_assignment_store() -> TieredScheduleAssignmentStore:
    return MemoryTieredScheduleAssignmentStore(items={}, order=[])


@dataclass
class CachedTieredScheduleAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredScheduleAssignmentStore
    entries: dict[str, TieredScheduleAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredScheduleAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredScheduleAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredScheduleAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredScheduleAssignment]:
        return self.inner.list()


def new_cached_tiered_schedule_assignment_store(
    inner: MemoryTieredScheduleAssignmentStore,
    ttl: int,
    clock: Clock,
) -> TieredScheduleAssignmentStore:
    return CachedTieredScheduleAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredScheduleAssignmentQuery:
    """Selects tiered schedule assignments. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredScheduleAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredScheduleAssignment]) -> list[TieredScheduleAssignment]:
        matched: list[TieredScheduleAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schedule_assignments(
    store: TieredScheduleAssignmentStore,
    query: TieredScheduleAssignmentQuery,
) -> list[TieredScheduleAssignment]:
    return query.apply(store.list())


class TieredScheduleAssignmentModifier(Protocol):
    """One step of the tiered schedule assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredScheduleAssignment, value: float) -> float: ...


@dataclass
class TieredScheduleAssignmentCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: TieredScheduleAssignment, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RoundingTieredScheduleAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredScheduleAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredScheduleAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredScheduleAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredScheduleAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredScheduleAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredScheduleAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredScheduleAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduleAssignmentEngine:
    """Runs the tiered schedule assignment steps in order and keeps a trace of each."""

    steps: list[TieredScheduleAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredScheduleAssignment) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[TieredScheduleAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_schedule_assignment_engine() -> TieredScheduleAssignmentEngine:
    return TieredScheduleAssignmentEngine(
        steps=[TieredScheduleAssignmentCapacityOffsetAdjuster(weight=0.15), RoundingTieredScheduleAssignmentAdjuster(step=0.05), TieredTieredScheduleAssignmentAdjuster(bounds=[3484.0, 4534.0, 6435.0], rates=[0.97, 0.91, 1.1]), CapTieredScheduleAssignmentAdjuster(cap=41263.0), MinimumTieredScheduleAssignmentAdjuster(minimum=5.2)],
        trace=[],
        floor=0.9,
        ceiling=11595.5,
    )


def probe_tiered_schedule_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-schedule-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tiered_schedule_assignment_code(code: str) -> str:
    """Puts a tiered schedule assignment code in its canonical TSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSA-"):
        return clean
    return f"TSA-{clean.replace(' ', '-')}"


def tiered_schedule_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
