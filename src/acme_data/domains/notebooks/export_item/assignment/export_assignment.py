"""Export assignments: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ExportAssignmentStatus(StrEnum):
    """Where a export assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExportAssignment:
    """One export assignment, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    ends_at: int
    batch_size: int
    expires_at: int
    pinned: bool
    feature_name: str
    status: ExportAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExportAssignmentStatus) -> bool:
        match self.status:
            case ExportAssignmentStatus.REQUESTED:
                return next_ == ExportAssignmentStatus.REVOKED
            case ExportAssignmentStatus.GRANTED:
                match next_:
                    case ExportAssignmentStatus.REVOKED | ExportAssignmentStatus.EXPIRED:
                        return True
                return False
            case ExportAssignmentStatus.REVOKED:
                return next_ == ExportAssignmentStatus.EXPIRED
        return False

    def move_to(self, next_: ExportAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) - float(self.ends_at), 2)

    def copy(self) -> ExportAssignment:
        return ExportAssignment(
            code=self.code,
            label=self.label,
            tags=self.tags,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            expires_at=self.expires_at,
            pinned=self.pinned,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_export_assignment(code: str, label: str) -> ExportAssignment:
    """Starts a export assignment in status requested."""
    return ExportAssignment(
        code=code,
        label=label,
        tags=[],
        ends_at=0,
        batch_size=0,
        expires_at=0,
        pinned=False,
        feature_name="",
        status=ExportAssignmentStatus.REQUESTED,
    )


class ExportAssignmentRule(Protocol):
    """A rule a export assignment must pass. Check returns its problems, or none."""

    def check(self, item: ExportAssignment) -> list[str]: ...


@dataclass
class ExportAssignmentRequiredLabelRule:
    message: str

    def check(self, item: ExportAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportAssignmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ExportAssignment) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ExportAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ExportAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportAssignmentEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExportAssignment) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportAssignmentValidator:
    """Runs every rule of a export assignment."""

    rules: list[ExportAssignmentRule]

    def validate(self, item: ExportAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_assignment_validator() -> ExportAssignmentValidator:
    return ExportAssignmentValidator(
        rules=[ExportAssignmentRequiredLabelRule(message="export assignment needs an entry"), ExportAssignmentExpiresAtRangeRule(min=3600, max=86400), ExportAssignmentCodeLengthRule(max_length=80), ExportAssignmentEndsAtRangeRule(min=64, max=120)],
    )


class ExportAssignmentStore(Protocol):
    """Keeps export assignments by code."""

    def find(self, code: str) -> ExportAssignment | None: ...

    def save(self, item: ExportAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportAssignment]: ...


@dataclass
class MemoryExportAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportAssignment]
    order: list[str]

    def find(self, code: str) -> ExportAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportAssignment) -> None:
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

    def list(self) -> list[ExportAssignment]:
        out: list[ExportAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_assignment_store() -> ExportAssignmentStore:
    return MemoryExportAssignmentStore(items={}, order=[])


@dataclass
class CachedExportAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportAssignmentStore
    entries: dict[str, ExportAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportAssignment]:
        return self.inner.list()


def new_cached_export_assignment_store(
    inner: MemoryExportAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ExportAssignmentStore:
    return CachedExportAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportAssignmentQuery:
    """Selects export assignments. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportAssignment]) -> list[ExportAssignment]:
        matched: list[ExportAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_assignments(store: ExportAssignmentStore, query: ExportAssignmentQuery) -> list[ExportAssignment]:
    return query.apply(store.list())


class ExportAssignmentAdjuster(Protocol):
    """One step of the export assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportAssignment, value: float) -> float: ...


@dataclass
class ExportAssignmentExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ExportAssignment, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumExportAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExportAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapExportAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelExportAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExportAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExportAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportAssignmentEngine:
    """Runs the export assignment steps in order and keeps a trace of each."""

    steps: list[ExportAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportAssignment) -> float:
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

    def evaluate_all(self, items: list[ExportAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_assignment_engine(flags: Registry) -> ExportAssignmentEngine:
    return ExportAssignmentEngine(
        steps=[ExportAssignmentExpiresAtOffsetAdjuster(weight=0.05), MinimumExportAssignmentAdjuster(minimum=16.6), CapExportAssignmentAdjuster(cap=38197.0), LabelExportAssignmentAdjuster(factors={"east": 1.05, "west": 1.3, "online": 0.89}), FlaggedExportAssignmentAdjuster(flags=flags, flag="export-assignment-pending", percent=3.4)],
        trace=[],
        floor=2.5,
        ceiling=79121.6,
    )


@dataclass
class ExportAssignmentWorkflow:
    """Moves export assignments through their life cycle and keeps a journal of what it did."""

    store: ExportAssignmentStore
    validator: ExportAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: ExportAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportAssignmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportAssignmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export assignment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_export_assignment_workflow(
    store: ExportAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> ExportAssignmentWorkflow:
    return ExportAssignmentWorkflow(
        store=store,
        validator=default_export_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_export_assignment_engine(flags),
    )


def merge_export_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def export_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def export_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
