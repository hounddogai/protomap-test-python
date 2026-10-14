"""Purpose assignments: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.budget.retention_budget import retention_budget_bucket
from acme_data.domains.governance.retention.budget.strict_retention_estimate import StrictRetentionEstimate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PurposeAssignmentStatus(StrEnum):
    """Where a purpose assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PurposeAssignment:
    """One purpose assignment, with what the planners need to act on it."""

    code: str
    name: str
    ends_at: int
    column: str
    owner_id: str
    source: str
    active: bool
    notes: str
    title: str
    status: PurposeAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PurposeAssignmentStatus) -> bool:
        match self.status:
            case PurposeAssignmentStatus.IDLE:
                return next_ == PurposeAssignmentStatus.DRAINING
            case PurposeAssignmentStatus.WARMING:
                return next_ == PurposeAssignmentStatus.READY or next_ == PurposeAssignmentStatus.DRAINING
            case PurposeAssignmentStatus.READY:
                return next_ == PurposeAssignmentStatus.DRAINING or next_ == PurposeAssignmentStatus.STOPPED
            case PurposeAssignmentStatus.DRAINING:
                match next_:
                    case PurposeAssignmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> PurposeAssignment:
        return PurposeAssignment(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            column=self.column,
            owner_id=self.owner_id,
            source=self.source,
            active=self.active,
            notes=self.notes,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_purpose_assignment(code: str, name: str) -> PurposeAssignment:
    """Starts a purpose assignment in status idle."""
    return PurposeAssignment(
        code=code,
        name=name,
        ends_at=0,
        column="",
        owner_id="",
        source="",
        active=False,
        notes="",
        title="",
        status=PurposeAssignmentStatus.IDLE,
    )


class PurposeAssignmentRule(Protocol):
    """A rule a purpose assignment must pass. Check returns its problems, or none."""

    def check(self, item: PurposeAssignment) -> list[str]: ...


@dataclass
class PurposeAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: PurposeAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAssignmentColumnLengthRule:
    max_length: int

    def check(self, item: PurposeAssignment) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PurposeAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeAssignmentOwnerIdLengthRule:
    max_length: int

    def check(self, item: PurposeAssignment) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAssignmentNameLengthRule:
    max_length: int

    def check(self, item: PurposeAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAssignmentValidator:
    """Runs every rule of a purpose assignment."""

    rules: list[PurposeAssignmentRule]

    def validate(self, item: PurposeAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_assignment_validator() -> PurposeAssignmentValidator:
    return PurposeAssignmentValidator(
        rules=[PurposeAssignmentCodeLengthRule(max_length=120), PurposeAssignmentColumnLengthRule(max_length=120), PurposeAssignmentRequiredCodeRule(message="purpose assignment needs this field"), PurposeAssignmentOwnerIdLengthRule(max_length=86400), PurposeAssignmentNameLengthRule(max_length=80)],
    )


class PurposeAssignmentStore(Protocol):
    """Keeps purpose assignments by code."""

    def find(self, code: str) -> PurposeAssignment | None: ...

    def save(self, item: PurposeAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeAssignment]: ...


@dataclass
class MemoryPurposeAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeAssignment]
    order: list[str]

    def find(self, code: str) -> PurposeAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeAssignment) -> None:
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

    def list(self) -> list[PurposeAssignment]:
        out: list[PurposeAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_assignment_store() -> PurposeAssignmentStore:
    return MemoryPurposeAssignmentStore(items={}, order=[])


@dataclass
class CachedPurposeAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeAssignmentStore
    entries: dict[str, PurposeAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeAssignment]:
        return self.inner.list()


def new_cached_purpose_assignment_store(
    inner: MemoryPurposeAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PurposeAssignmentStore:
    return CachedPurposeAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeAssignmentQuery:
    """Selects purpose assignments. Empty fields match all."""

    source: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeAssignment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeAssignment]) -> list[PurposeAssignment]:
        matched: list[PurposeAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_assignments(
    store: PurposeAssignmentStore,
    query: PurposeAssignmentQuery,
) -> list[PurposeAssignment]:
    return query.apply(store.list())


class PurposeAssignmentAdjuster(Protocol):
    """One step of the purpose assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeAssignment, value: float) -> float: ...


@dataclass
class CapPurposeAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPurposeAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPurposeAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPurposeAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PurposeAssignmentEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: PurposeAssignment, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class SourcePurposeAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PurposeAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PurposeAssignmentEngine:
    """Runs the purpose assignment steps in order and keeps a trace of each."""

    steps: list[PurposeAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PurposeAssignment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PurposeAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_purpose_assignment_engine(flags: Registry) -> PurposeAssignmentEngine:
    return PurposeAssignmentEngine(
        steps=[CapPurposeAssignmentAdjuster(cap=28368.0), FlaggedPurposeAssignmentAdjuster(flags=flags, flag="purpose-assignment-rolling", percent=-0.2), RoundingPurposeAssignmentAdjuster(step=1.0), TieredPurposeAssignmentAdjuster(bounds=[1520.0, 7204.0], rates=[0.86, 1.0]), PurposeAssignmentEndsAtOffsetAdjuster(weight=0.6), SourcePurposeAssignmentAdjuster(factors={"east": 1.24})],
        trace=[],
        floor=2.6,
        ceiling=16051.4,
    )


@dataclass
class PurposeAssignmentView:
    """How screens and exports show a purpose assignment."""

    code: str
    name: str
    ends_at: str
    column_text: str
    owner_id: str
    source_text: str
    active: str
    notes: str
    title_text: str
    status_label: str


def to_purpose_assignment_view(item: PurposeAssignment) -> PurposeAssignmentView:
    return PurposeAssignmentView(
        code=item.code,
        name=truncate(item.name, 64),
        ends_at=str(item.ends_at),
        column_text=item.column,
        owner_id=item.owner_id,
        source_text=item.source,
        active=f"{item.active}",
        notes=item.notes,
        title_text=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_purpose_assignment_views(items: list[PurposeAssignment]) -> list[PurposeAssignmentView]:
    views: list[PurposeAssignmentView] = []
    for item in items:
        views.append(to_purpose_assignment_view(item))
    return views


def sum_purpose_assignment_view(view: PurposeAssignmentView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


@dataclass
class PurposeAssignmentWorkflow:
    """Moves purpose assignments through their life cycle and keeps a journal of what it did."""

    store: PurposeAssignmentStore
    validator: PurposeAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: PurposeAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeAssignmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeAssignmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose assignment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_purpose_assignment_workflow(
    store: PurposeAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> PurposeAssignmentWorkflow:
    return PurposeAssignmentWorkflow(
        store=store,
        validator=default_purpose_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_assignment_engine(flags),
    )


def purpose_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def purpose_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_purpose_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_retention_estimates_for_assignment(items: list[StrictRetentionEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_purpose_assignments_from_estimate(items: list[StrictRetentionEstimate]) -> list[PurposeAssignment]:
    out: list[PurposeAssignment] = []
    for item in items:
        derived = new_purpose_assignment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_purpose_assignment(item: PurposeAssignment) -> str:
    return retention_budget_bucket(item.measured_value())
