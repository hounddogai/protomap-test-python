"""Strict snapshot assignments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StrictSnapshotAssignmentStatus(StrEnum):
    """Where a strict snapshot assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictSnapshotAssignment:
    """A strict snapshot assignment as the snapshot team keeps it."""

    code: str
    label: str
    schema_version: int
    category: str
    maximum: float
    sample_rate: float
    model_id: str
    column: str
    status: StrictSnapshotAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSnapshotAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictSnapshotAssignmentStatus) -> bool:
        match self.status:
            case StrictSnapshotAssignmentStatus.OPEN:
                match next_:
                    case StrictSnapshotAssignmentStatus.RESOLVED:
                        return True
                return False
            case StrictSnapshotAssignmentStatus.IN_REVIEW:
                match next_:
                    case StrictSnapshotAssignmentStatus.ARCHIVED:
                        return True
                return False
            case StrictSnapshotAssignmentStatus.RESOLVED:
                match next_:
                    case StrictSnapshotAssignmentStatus.REOPENED | StrictSnapshotAssignmentStatus.ARCHIVED:
                        return True
                return False
            case StrictSnapshotAssignmentStatus.REOPENED:
                return next_ == StrictSnapshotAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictSnapshotAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict snapshot assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'strict snapshot assignment'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.maximum - self.sample_rate, 2)

    def copy(self) -> StrictSnapshotAssignment:
        return StrictSnapshotAssignment(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            category=self.category,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            model_id=self.model_id,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_snapshot_assignment(code: str, label: str) -> StrictSnapshotAssignment:
    """Starts a strict snapshot assignment in status open."""
    return StrictSnapshotAssignment(
        code=code,
        label=label,
        schema_version=0,
        category="",
        maximum=0.0,
        sample_rate=0.0,
        model_id="",
        column="",
        status=StrictSnapshotAssignmentStatus.OPEN,
    )


class StrictSnapshotAssignmentRule(Protocol):
    """A rule a strict snapshot assignment must pass. Check returns its problems, or none."""

    def check(self, item: StrictSnapshotAssignment) -> list[str]: ...


@dataclass
class StrictSnapshotAssignmentRequiredModelIdRule:
    message: str

    def check(self, item: StrictSnapshotAssignment) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSnapshotAssignmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictSnapshotAssignment) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictSnapshotAssignmentRequiredCodeRule:
    message: str

    def check(self, item: StrictSnapshotAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSnapshotAssignmentModelIdLengthRule:
    max_length: int

    def check(self, item: StrictSnapshotAssignment) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSnapshotAssignmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StrictSnapshotAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class StrictSnapshotAssignmentValidator:
    """Runs every rule of a strict snapshot assignment."""

    rules: list[StrictSnapshotAssignmentRule]

    def validate(self, item: StrictSnapshotAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictSnapshotAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictSnapshotAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_snapshot_assignment_validator() -> StrictSnapshotAssignmentValidator:
    return StrictSnapshotAssignmentValidator(
        rules=[StrictSnapshotAssignmentRequiredModelIdRule(message="strict snapshot assignment needs this field"), StrictSnapshotAssignmentSampleRateRangeRule(min=9.2, max=851.3), StrictSnapshotAssignmentRequiredCodeRule(message="strict snapshot assignment needs an entry"), StrictSnapshotAssignmentModelIdLengthRule(max_length=80), StrictSnapshotAssignmentAllowedLabelRule(allowed=[])],
    )


class StrictSnapshotAssignmentStore(Protocol):
    """Keeps strict snapshot assignments by code."""

    def find(self, code: str) -> StrictSnapshotAssignment | None: ...

    def save(self, item: StrictSnapshotAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSnapshotAssignment]: ...


@dataclass
class MemoryStrictSnapshotAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSnapshotAssignment]
    order: list[str]

    def find(self, code: str) -> StrictSnapshotAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSnapshotAssignment) -> None:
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

    def list(self) -> list[StrictSnapshotAssignment]:
        out: list[StrictSnapshotAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_snapshot_assignment_store() -> StrictSnapshotAssignmentStore:
    return MemoryStrictSnapshotAssignmentStore(items={}, order=[])


@dataclass
class CachedStrictSnapshotAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSnapshotAssignmentStore
    entries: dict[str, StrictSnapshotAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSnapshotAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSnapshotAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSnapshotAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSnapshotAssignment]:
        return self.inner.list()


def new_cached_strict_snapshot_assignment_store(
    inner: MemoryStrictSnapshotAssignmentStore,
    ttl: int,
    clock: Clock,
) -> StrictSnapshotAssignmentStore:
    return CachedStrictSnapshotAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSnapshotAssignmentQuery:
    """Selects strict snapshot assignments. Empty fields match all."""

    category: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSnapshotAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSnapshotAssignment]) -> list[StrictSnapshotAssignment]:
        matched: list[StrictSnapshotAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_snapshot_assignments(
    store: StrictSnapshotAssignmentStore,
    query: StrictSnapshotAssignmentQuery,
) -> list[StrictSnapshotAssignment]:
    return query.apply(store.list())


class StrictSnapshotAssignmentModifier(Protocol):
    """One step of the strict snapshot assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictSnapshotAssignment, value: float) -> float: ...


@dataclass
class RoundingStrictSnapshotAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictSnapshotAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStrictSnapshotAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictSnapshotAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictSnapshotAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictSnapshotAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictSnapshotAssignmentEngine:
    """Runs the strict snapshot assignment steps in order and keeps a trace of each."""

    steps: list[StrictSnapshotAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictSnapshotAssignment) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[StrictSnapshotAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_snapshot_assignment_engine() -> StrictSnapshotAssignmentEngine:
    return StrictSnapshotAssignmentEngine(
        steps=[RoundingStrictSnapshotAssignmentAdjuster(step=0.05), PercentStrictSnapshotAssignmentAdjuster(percent=-1.8), CapStrictSnapshotAssignmentAdjuster(cap=36119.0)],
        trace=[],
        floor=4.1,
        ceiling=70958.9,
    )


@dataclass
class StrictSnapshotAssignmentCoordinator:
    """Moves strict snapshot assignments through their life cycle and keeps a journal of what it did."""

    store: StrictSnapshotAssignmentStore
    validator: StrictSnapshotAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: StrictSnapshotAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict snapshot assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictSnapshotAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict snapshot assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictSnapshotAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict snapshot assignment {code} not found")
        result = self.engine.price(item)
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


def new_strict_snapshot_assignment_coordinator(
    store: StrictSnapshotAssignmentStore,
    clock: Clock,
) -> StrictSnapshotAssignmentCoordinator:
    return StrictSnapshotAssignmentCoordinator(
        store=store,
        validator=default_strict_snapshot_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_snapshot_assignment_engine(),
    )


def strict_snapshot_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_strict_snapshot_assignment(score: float) -> str:
    """Names the band a strict snapshot assignment score falls in."""
    if score < 26.1:
        return "minimal"
    if score < 47.7:
        return "ok"
    if score < 67.9:
        return "watch"
    return "medium"
