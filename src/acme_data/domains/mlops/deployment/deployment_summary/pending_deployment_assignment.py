"""Pending deployment assignments: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.plan.rollback_plan import RollbackPlan, classify_rollback_plan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingDeploymentAssignmentStatus(StrEnum):
    """Where a pending deployment assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingDeploymentAssignment:
    """The record of a pending deployment assignment and its current status."""

    code: str
    name: str
    pinned: bool
    dataset_id: str
    notes: str
    batch_size: int
    duration_minutes: int
    status: PendingDeploymentAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeploymentAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingDeploymentAssignmentStatus) -> bool:
        match self.status:
            case PendingDeploymentAssignmentStatus.DRAFT:
                return next_ == PendingDeploymentAssignmentStatus.SUSPENDED or next_ == PendingDeploymentAssignmentStatus.CLOSED
            case PendingDeploymentAssignmentStatus.PENDING:
                match next_:
                    case PendingDeploymentAssignmentStatus.ACTIVE | PendingDeploymentAssignmentStatus.SUSPENDED:
                        return True
                return False
            case PendingDeploymentAssignmentStatus.ACTIVE:
                match next_:
                    case PendingDeploymentAssignmentStatus.SUSPENDED | PendingDeploymentAssignmentStatus.CLOSED:
                        return True
                return False
            case PendingDeploymentAssignmentStatus.SUSPENDED:
                return next_ == PendingDeploymentAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: PendingDeploymentAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending deployment assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.batch_size), 2)

    def copy(self) -> PendingDeploymentAssignment:
        return PendingDeploymentAssignment(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            dataset_id=self.dataset_id,
            notes=self.notes,
            batch_size=self.batch_size,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_deployment_assignment(code: str, name: str) -> PendingDeploymentAssignment:
    """Starts a pending deployment assignment in status draft."""
    return PendingDeploymentAssignment(
        code=code,
        name=name,
        pinned=False,
        dataset_id="",
        notes="",
        batch_size=0,
        duration_minutes=0,
        status=PendingDeploymentAssignmentStatus.DRAFT,
    )


class PendingDeploymentAssignmentRule(Protocol):
    """A rule a pending deployment assignment must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeploymentAssignment) -> list[str]: ...


@dataclass
class PendingDeploymentAssignmentRequiredDatasetIdRule:
    message: str

    def check(self, item: PendingDeploymentAssignment) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentAssignmentPinnedGuardRule:
    limit: int

    def check(self, item: PendingDeploymentAssignment) -> list[str]:
        if item.pinned and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PendingDeploymentAssignmentNotesLengthRule:
    max_length: int

    def check(self, item: PendingDeploymentAssignment) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeploymentAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PendingDeploymentAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentAssignmentBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PendingDeploymentAssignment) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class PendingDeploymentAssignmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: PendingDeploymentAssignment) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingDeploymentAssignmentValidator:
    """Runs every rule of a pending deployment assignment."""

    rules: list[PendingDeploymentAssignmentRule]

    def validate(self, item: PendingDeploymentAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDeploymentAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeploymentAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_deployment_assignment_validator() -> PendingDeploymentAssignmentValidator:
    return PendingDeploymentAssignmentValidator(
        rules=[PendingDeploymentAssignmentRequiredDatasetIdRule(message="pending deployment assignment needs a value"), PendingDeploymentAssignmentPinnedGuardRule(limit=86400), PendingDeploymentAssignmentNotesLengthRule(max_length=255), PendingDeploymentAssignmentRequiredCodeRule(message="pending deployment assignment needs a value"), PendingDeploymentAssignmentBatchSizeRangeRule(min=80, max=1000), PendingDeploymentAssignmentDurationMinutesRangeRule(min=255, max=3600)],
    )


class PendingDeploymentAssignmentStore(Protocol):
    """Keeps pending deployment assignments by code."""

    def find(self, code: str) -> PendingDeploymentAssignment | None: ...

    def save(self, item: PendingDeploymentAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDeploymentAssignment]: ...


@dataclass
class MemoryPendingDeploymentAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDeploymentAssignment]
    order: list[str]

    def find(self, code: str) -> PendingDeploymentAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDeploymentAssignment) -> None:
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

    def list(self) -> list[PendingDeploymentAssignment]:
        out: list[PendingDeploymentAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_deployment_assignment_store() -> PendingDeploymentAssignmentStore:
    return MemoryPendingDeploymentAssignmentStore(items={}, order=[])


@dataclass
class CachedPendingDeploymentAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDeploymentAssignmentStore
    entries: dict[str, PendingDeploymentAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDeploymentAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDeploymentAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDeploymentAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDeploymentAssignment]:
        return self.inner.list()


def new_cached_pending_deployment_assignment_store(
    inner: MemoryPendingDeploymentAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PendingDeploymentAssignmentStore:
    return CachedPendingDeploymentAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDeploymentAssignmentQuery:
    """Selects pending deployment assignments. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDeploymentAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDeploymentAssignment]) -> list[PendingDeploymentAssignment]:
        matched: list[PendingDeploymentAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_deployment_assignments(
    store: PendingDeploymentAssignmentStore,
    query: PendingDeploymentAssignmentQuery,
) -> list[PendingDeploymentAssignment]:
    return query.apply(store.list())


class PendingDeploymentAssignmentFactor(Protocol):
    """One step of the pending deployment assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDeploymentAssignment, value: float) -> float: ...


@dataclass
class CapPendingDeploymentAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDeploymentAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPendingDeploymentAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingDeploymentAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingDeploymentAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingDeploymentAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NamePendingDeploymentAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingDeploymentAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingDeploymentAssignmentEngine:
    """Runs the pending deployment assignment steps in order and keeps a trace of each."""

    steps: list[PendingDeploymentAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingDeploymentAssignment) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingDeploymentAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_deployment_assignment_engine() -> PendingDeploymentAssignmentEngine:
    return PendingDeploymentAssignmentEngine(
        steps=[CapPendingDeploymentAssignmentAdjuster(cap=24500.0), TieredPendingDeploymentAssignmentAdjuster(bounds=[3305.0, 5724.0], rates=[0.84, 0.88]), MinimumPendingDeploymentAssignmentAdjuster(minimum=20.8), NamePendingDeploymentAssignmentAdjuster(factors={"retail": 1.25, "west": 1.28, "north": 0.77})],
        trace=[],
        floor=1.9,
        ceiling=84697.3,
    )


@dataclass
class PendingDeploymentAssignmentCoordinator:
    """Moves pending deployment assignments through their life cycle and keeps a journal of what it did."""

    store: PendingDeploymentAssignmentStore
    validator: PendingDeploymentAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: PendingDeploymentAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending deployment assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingDeploymentAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending deployment assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingDeploymentAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending deployment assignment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_pending_deployment_assignment_coordinator(
    store: PendingDeploymentAssignmentStore,
    clock: Clock,
) -> PendingDeploymentAssignmentCoordinator:
    return PendingDeploymentAssignmentCoordinator(
        store=store,
        validator=default_pending_deployment_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_deployment_assignment_engine(),
    )


def probe_pending_deployment_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-deployment-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_deployment_assignment(score: float) -> str:
    """Names the band a pending deployment assignment score falls in."""
    if score < 27.6:
        return "low"
    if score < 88.1:
        return "ok"
    if score < 95.6:
        return "elevated"
    if score < 95.9:
        return "high"
    return "watch"


def summarize_rollback_plans_for_assignment(items: list[RollbackPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_pending_deployment_assignments_from_plan(items: list[RollbackPlan]) -> list[PendingDeploymentAssignment]:
    out: list[PendingDeploymentAssignment] = []
    for item in items:
        derived = new_pending_deployment_assignment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_pending_deployment_assignment(item: PendingDeploymentAssignment) -> str:
    return classify_rollback_plan(item.adjusted_total())
