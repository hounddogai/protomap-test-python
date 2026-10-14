"""Capped evaluation assignments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CappedEvaluationAssignmentStatus(StrEnum):
    """Where a capped evaluation assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedEvaluationAssignment:
    """One capped evaluation assignment, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    duration_minutes: int
    channel: str
    feature_name: str
    unit: str
    status: CappedEvaluationAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedEvaluationAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedEvaluationAssignmentStatus) -> bool:
        match self.status:
            case CappedEvaluationAssignmentStatus.IDLE:
                match next_:
                    case CappedEvaluationAssignmentStatus.DRAINING:
                        return True
                return False
            case CappedEvaluationAssignmentStatus.WARMING:
                return next_ == CappedEvaluationAssignmentStatus.DRAINING
            case CappedEvaluationAssignmentStatus.READY:
                match next_:
                    case CappedEvaluationAssignmentStatus.DRAINING | CappedEvaluationAssignmentStatus.STOPPED:
                        return True
                return False
            case CappedEvaluationAssignmentStatus.DRAINING:
                match next_:
                    case CappedEvaluationAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedEvaluationAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped evaluation assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped evaluation assignment'} {self.code}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> CappedEvaluationAssignment:
        return CappedEvaluationAssignment(
            code=self.code,
            name=self.name,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            channel=self.channel,
            feature_name=self.feature_name,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_evaluation_assignment(code: str, name: str) -> CappedEvaluationAssignment:
    """Starts a capped evaluation assignment in status idle."""
    return CappedEvaluationAssignment(
        code=code,
        name=name,
        partition="",
        duration_minutes=0,
        channel="",
        feature_name="",
        unit="",
        status=CappedEvaluationAssignmentStatus.IDLE,
    )


class CappedEvaluationAssignmentRule(Protocol):
    """A rule a capped evaluation assignment must pass. Check returns its problems, or none."""

    def check(self, item: CappedEvaluationAssignment) -> list[str]: ...


@dataclass
class CappedEvaluationAssignmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CappedEvaluationAssignment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class CappedEvaluationAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: CappedEvaluationAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedEvaluationAssignmentRequiredPartitionRule:
    message: str

    def check(self, item: CappedEvaluationAssignment) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedEvaluationAssignmentValidator:
    """Runs every rule of a capped evaluation assignment."""

    rules: list[CappedEvaluationAssignmentRule]

    def validate(self, item: CappedEvaluationAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedEvaluationAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedEvaluationAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_evaluation_assignment_validator() -> CappedEvaluationAssignmentValidator:
    return CappedEvaluationAssignmentValidator(
        rules=[CappedEvaluationAssignmentDurationMinutesRangeRule(min=3600, max=86400), CappedEvaluationAssignmentCodeLengthRule(max_length=120), CappedEvaluationAssignmentRequiredPartitionRule(message="capped evaluation assignment needs this field")],
    )


class CappedEvaluationAssignmentStore(Protocol):
    """Keeps capped evaluation assignments by code."""

    def find(self, code: str) -> CappedEvaluationAssignment | None: ...

    def save(self, item: CappedEvaluationAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedEvaluationAssignment]: ...


@dataclass
class MemoryCappedEvaluationAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedEvaluationAssignment]
    order: list[str]

    def find(self, code: str) -> CappedEvaluationAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedEvaluationAssignment) -> None:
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

    def list(self) -> list[CappedEvaluationAssignment]:
        out: list[CappedEvaluationAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_evaluation_assignment_store() -> CappedEvaluationAssignmentStore:
    return MemoryCappedEvaluationAssignmentStore(items={}, order=[])


@dataclass
class CachedCappedEvaluationAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedEvaluationAssignmentStore
    entries: dict[str, CappedEvaluationAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedEvaluationAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedEvaluationAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedEvaluationAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedEvaluationAssignment]:
        return self.inner.list()


def new_cached_capped_evaluation_assignment_store(
    inner: MemoryCappedEvaluationAssignmentStore,
    ttl: int,
    clock: Clock,
) -> CappedEvaluationAssignmentStore:
    return CachedCappedEvaluationAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedEvaluationAssignmentQuery:
    """Selects capped evaluation assignments. Empty fields match all."""

    channel: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedEvaluationAssignment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedEvaluationAssignment]) -> list[CappedEvaluationAssignment]:
        matched: list[CappedEvaluationAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_evaluation_assignments(
    store: CappedEvaluationAssignmentStore,
    query: CappedEvaluationAssignmentQuery,
) -> list[CappedEvaluationAssignment]:
    return query.apply(store.list())


@dataclass
class CappedEvaluationAssignmentCoordinator:
    """Moves capped evaluation assignments through their life cycle and keeps a journal of what it did."""

    store: CappedEvaluationAssignmentStore
    validator: CappedEvaluationAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped evaluation assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedEvaluationAssignmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped evaluation assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedEvaluationAssignmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_capped_evaluation_assignment_coordinator(
    store: CappedEvaluationAssignmentStore,
    clock: Clock,
) -> CappedEvaluationAssignmentCoordinator:
    return CappedEvaluationAssignmentCoordinator(
        store=store,
        validator=default_capped_evaluation_assignment_validator(),
        clock=clock,
        journal=[],
    )


def capped_evaluation_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_evaluation_assignment_code(code: str) -> str:
    """Puts a capped evaluation assignment code in its canonical CEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEA-"):
        return clean
    return f"CEA-{clean.replace(' ', '-')}"
