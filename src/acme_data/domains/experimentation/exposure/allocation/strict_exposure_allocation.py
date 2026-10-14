"""Strict exposure allocations: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_draft.experiment_cycle import ExperimentCycle
from acme_data.domains.experimentation.experiment.experiment_draft.global_experiment_variance import (
    classify_global_experiment_variance,
)
from acme_data.domains.experimentation.guardrail.policy.global_guardrail_mapping import (
    GlobalGuardrailMapping,
    classify_global_guardrail_mapping,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class StrictExposureAllocationStatus(StrEnum):
    """Where a strict exposure allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictExposureAllocation:
    """A strict exposure allocation as the exposure team keeps it."""

    code: str
    name: str
    updated_at: int
    reviewer: str
    active: bool
    weight: float
    grace_days: int
    cost: float
    segment: str
    status: StrictExposureAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExposureAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictExposureAllocationStatus) -> bool:
        match self.status:
            case StrictExposureAllocationStatus.IDLE:
                return next_ == StrictExposureAllocationStatus.DRAINING
            case StrictExposureAllocationStatus.WARMING:
                return next_ == StrictExposureAllocationStatus.DRAINING or next_ == StrictExposureAllocationStatus.STOPPED
            case StrictExposureAllocationStatus.READY:
                match next_:
                    case StrictExposureAllocationStatus.DRAINING | StrictExposureAllocationStatus.STOPPED:
                        return True
                return False
            case StrictExposureAllocationStatus.DRAINING:
                match next_:
                    case StrictExposureAllocationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictExposureAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict exposure allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.grace_days) * float(self.updated_at), 2)

    def copy(self) -> StrictExposureAllocation:
        return StrictExposureAllocation(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            reviewer=self.reviewer,
            active=self.active,
            weight=self.weight,
            grace_days=self.grace_days,
            cost=self.cost,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_exposure_allocation(code: str, name: str) -> StrictExposureAllocation:
    """Starts a strict exposure allocation in status idle."""
    return StrictExposureAllocation(
        code=code,
        name=name,
        updated_at=0,
        reviewer="",
        active=False,
        weight=0.0,
        grace_days=0,
        cost=0.0,
        segment="",
        status=StrictExposureAllocationStatus.IDLE,
    )


class StrictExposureAllocationRule(Protocol):
    """A rule a strict exposure allocation must pass. Check returns its problems, or none."""

    def check(self, item: StrictExposureAllocation) -> list[str]: ...


@dataclass
class StrictExposureAllocationUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictExposureAllocation) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class StrictExposureAllocationReviewerLengthRule:
    max_length: int

    def check(self, item: StrictExposureAllocation) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExposureAllocationCodeLengthRule:
    max_length: int

    def check(self, item: StrictExposureAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExposureAllocationRequiredNameRule:
    message: str

    def check(self, item: StrictExposureAllocation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExposureAllocationValidator:
    """Runs every rule of a strict exposure allocation."""

    rules: list[StrictExposureAllocationRule]

    def validate(self, item: StrictExposureAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictExposureAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExposureAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_exposure_allocation_validator() -> StrictExposureAllocationValidator:
    return StrictExposureAllocationValidator(
        rules=[StrictExposureAllocationUpdatedAtRangeRule(min=3600, max=3600), StrictExposureAllocationReviewerLengthRule(max_length=1000), StrictExposureAllocationCodeLengthRule(max_length=86400), StrictExposureAllocationRequiredNameRule(message="strict exposure allocation needs this field")],
    )


class StrictExposureAllocationStore(Protocol):
    """Keeps strict exposure allocations by code."""

    def find(self, code: str) -> StrictExposureAllocation | None: ...

    def save(self, item: StrictExposureAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExposureAllocation]: ...


@dataclass
class MemoryStrictExposureAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExposureAllocation]
    order: list[str]

    def find(self, code: str) -> StrictExposureAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExposureAllocation) -> None:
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

    def list(self) -> list[StrictExposureAllocation]:
        out: list[StrictExposureAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_exposure_allocation_store() -> StrictExposureAllocationStore:
    return MemoryStrictExposureAllocationStore(items={}, order=[])


@dataclass
class CachedStrictExposureAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExposureAllocationStore
    entries: dict[str, StrictExposureAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExposureAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExposureAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExposureAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExposureAllocation]:
        return self.inner.list()


def new_cached_strict_exposure_allocation_store(
    inner: MemoryStrictExposureAllocationStore,
    ttl: int,
    clock: Clock,
) -> StrictExposureAllocationStore:
    return CachedStrictExposureAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExposureAllocationQuery:
    """Selects strict exposure allocations. Empty fields match all."""

    segment: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExposureAllocation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExposureAllocation]) -> list[StrictExposureAllocation]:
        matched: list[StrictExposureAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_exposure_allocations(
    store: StrictExposureAllocationStore,
    query: StrictExposureAllocationQuery,
) -> list[StrictExposureAllocation]:
    return query.apply(store.list())


@dataclass
class StrictExposureAllocationWorkflow:
    """Moves strict exposure allocations through their life cycle and keeps a journal of what it did."""

    store: StrictExposureAllocationStore
    validator: StrictExposureAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict exposure allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictExposureAllocationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict exposure allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictExposureAllocationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_exposure_allocation_workflow(
    store: StrictExposureAllocationStore,
    clock: Clock,
) -> StrictExposureAllocationWorkflow:
    return StrictExposureAllocationWorkflow(
        store=store,
        validator=default_strict_exposure_allocation_validator(),
        clock=clock,
        journal=[],
    )


def merge_strict_exposure_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_exposure_allocation_code(code: str) -> str:
    """Puts a strict exposure allocation code in its canonical SEA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEA-"):
        return clean
    return f"SEA-{clean.replace(' ', '-')}"


def summarize_experiment_cycles_for_allocation(items: list[ExperimentCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_exposure_allocations_from_cycle(items: list[ExperimentCycle]) -> list[StrictExposureAllocation]:
    out: list[StrictExposureAllocation] = []
    for item in items:
        derived = new_strict_exposure_allocation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_strict_exposure_allocation(item: StrictExposureAllocation) -> str:
    return classify_global_experiment_variance(item.projected_load())


def summarize_global_guardrail_mappings_for_allocation(items: list[GlobalGuardrailMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_strict_exposure_allocations_from_mapping(
    items: list[GlobalGuardrailMapping],
) -> list[StrictExposureAllocation]:
    out: list[StrictExposureAllocation] = []
    for item in items:
        derived = new_strict_exposure_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_strict_exposure_allocation(item: StrictExposureAllocation) -> str:
    return classify_global_guardrail_mapping(item.projected_load())
