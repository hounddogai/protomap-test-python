"""Experiment allocations: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.assignment.lenient_variant_override import LenientVariantOverride
from acme_data.domains.experimentation.variant.assignment.regional_variant_assignment import (
    regional_variant_assignment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ExperimentAllocationStatus(StrEnum):
    """Where a experiment allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentAllocation:
    """One experiment allocation, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    capacity: int
    bytes_scanned: int
    ratio: float
    minimum: float
    description: str
    column: str
    revision: int
    owner_team: str
    status: ExperimentAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentAllocationStatus) -> bool:
        match self.status:
            case ExperimentAllocationStatus.NEW:
                match next_:
                    case ExperimentAllocationStatus.DONE | ExperimentAllocationStatus.FAILED:
                        return True
                return False
            case ExperimentAllocationStatus.QUEUED:
                return next_ == ExperimentAllocationStatus.DONE or next_ == ExperimentAllocationStatus.FAILED
            case ExperimentAllocationStatus.RUNNING:
                return next_ == ExperimentAllocationStatus.DONE
            case ExperimentAllocationStatus.DONE:
                return next_ == ExperimentAllocationStatus.FAILED
        return False

    def move_to(self, next_: ExperimentAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.capacity) + self.minimum, 2)

    def copy(self) -> ExperimentAllocation:
        return ExperimentAllocation(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            capacity=self.capacity,
            bytes_scanned=self.bytes_scanned,
            ratio=self.ratio,
            minimum=self.minimum,
            description=self.description,
            column=self.column,
            revision=self.revision,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_experiment_allocation(code: str, title: str) -> ExperimentAllocation:
    """Starts a experiment allocation in status new."""
    return ExperimentAllocation(
        code=code,
        title=title,
        expires_at=0,
        capacity=0,
        bytes_scanned=0,
        ratio=0.0,
        minimum=0.0,
        description="",
        column="",
        revision=0,
        owner_team="",
        status=ExperimentAllocationStatus.NEW,
    )


class ExperimentAllocationRule(Protocol):
    """A rule a experiment allocation must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentAllocation) -> list[str]: ...


@dataclass
class ExperimentAllocationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentAllocation) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ExperimentAllocationRequiredTitleRule:
    message: str

    def check(self, item: ExperimentAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentAllocationDescriptionLengthRule:
    max_length: int

    def check(self, item: ExperimentAllocation) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentAllocationValidator:
    """Runs every rule of a experiment allocation."""

    rules: list[ExperimentAllocationRule]

    def validate(self, item: ExperimentAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_allocation_validator() -> ExperimentAllocationValidator:
    return ExperimentAllocationValidator(
        rules=[ExperimentAllocationBytesScannedRangeRule(min=16, max=32), ExperimentAllocationRequiredTitleRule(message="experiment allocation needs a value"), ExperimentAllocationDescriptionLengthRule(max_length=120)],
    )


class ExperimentAllocationStore(Protocol):
    """Keeps experiment allocations by code."""

    def find(self, code: str) -> ExperimentAllocation | None: ...

    def save(self, item: ExperimentAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentAllocation]: ...


@dataclass
class MemoryExperimentAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentAllocation]
    order: list[str]

    def find(self, code: str) -> ExperimentAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentAllocation) -> None:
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

    def list(self) -> list[ExperimentAllocation]:
        out: list[ExperimentAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_allocation_store() -> ExperimentAllocationStore:
    return MemoryExperimentAllocationStore(items={}, order=[])


@dataclass
class CachedExperimentAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentAllocationStore
    entries: dict[str, ExperimentAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentAllocation]:
        return self.inner.list()


def new_cached_experiment_allocation_store(
    inner: MemoryExperimentAllocationStore,
    ttl: int,
    clock: Clock,
) -> ExperimentAllocationStore:
    return CachedExperimentAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentAllocationQuery:
    """Selects experiment allocations. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentAllocation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentAllocation]) -> list[ExperimentAllocation]:
        matched: list[ExperimentAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_allocations(
    store: ExperimentAllocationStore,
    query: ExperimentAllocationQuery,
) -> list[ExperimentAllocation]:
    return query.apply(store.list())


class ExperimentAllocationModifier(Protocol):
    """One step of the experiment allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentAllocation, value: float) -> float: ...


@dataclass
class ExperimentAllocationCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ExperimentAllocation, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class MinimumExperimentAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamExperimentAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ExperimentAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingExperimentAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapExperimentAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedExperimentAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentAllocationEngine:
    """Runs the experiment allocation steps in order and keeps a trace of each."""

    steps: list[ExperimentAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExperimentAllocation) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[ExperimentAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_experiment_allocation_engine(flags: Registry) -> ExperimentAllocationEngine:
    return ExperimentAllocationEngine(
        steps=[ExperimentAllocationCapacityOffsetAdjuster(weight=1.89), MinimumExperimentAllocationAdjuster(minimum=33.5), OwnerTeamExperimentAllocationAdjuster(factors={"central": 1.15, "south": 0.96, "west": 1.14}), RoundingExperimentAllocationAdjuster(step=0.25), CapExperimentAllocationAdjuster(cap=1962.0), FlaggedExperimentAllocationAdjuster(flags=flags, flag="experiment-allocation-legacy", percent=-6.6)],
        trace=[],
        floor=0.6,
        ceiling=17905.7,
    )


@dataclass
class ExperimentAllocationManager:
    """Moves experiment allocations through their life cycle and keeps a journal of what it did."""

    store: ExperimentAllocationStore
    validator: ExperimentAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentAllocationStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentAllocationStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment allocation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_experiment_allocation_manager(
    store: ExperimentAllocationStore,
    clock: Clock,
    flags: Registry,
) -> ExperimentAllocationManager:
    return ExperimentAllocationManager(
        store=store,
        validator=default_experiment_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_allocation_engine(flags),
    )


def normalize_experiment_allocation_code(code: str) -> str:
    """Puts a experiment allocation code in its canonical EA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EA-"):
        return clean
    return f"EA-{clean.replace(' ', '-')}"


def experiment_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_variant_overrides_for_allocation(items: list[LenientVariantOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_experiment_allocations_from_override(items: list[LenientVariantOverride]) -> list[ExperimentAllocation]:
    out: list[ExperimentAllocation] = []
    for item in items:
        derived = new_experiment_allocation(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_experiment_allocation(item: ExperimentAllocation) -> str:
    return regional_variant_assignment_bucket(item.weighted_volume())
