"""Pending shadow allocations: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_summary.batched_deployment_policy import (
    batched_deployment_policy_bucket,
)
from acme_data.domains.mlops.deployment.deployment_summary.strict_deployment_summary import StrictDeploymentSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingShadowAllocationStatus(StrEnum):
    """Where a pending shadow allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingShadowAllocation:
    """The record of a pending shadow allocation and its current status."""

    code: str
    label: str
    approved: bool
    version: int
    reviewer: str
    column: str
    status: PendingShadowAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingShadowAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingShadowAllocationStatus) -> bool:
        match self.status:
            case PendingShadowAllocationStatus.IDLE:
                match next_:
                    case PendingShadowAllocationStatus.READY | PendingShadowAllocationStatus.DRAINING:
                        return True
                return False
            case PendingShadowAllocationStatus.WARMING:
                return next_ == PendingShadowAllocationStatus.DRAINING
            case PendingShadowAllocationStatus.READY:
                return next_ == PendingShadowAllocationStatus.DRAINING or next_ == PendingShadowAllocationStatus.STOPPED
            case PendingShadowAllocationStatus.DRAINING:
                match next_:
                    case PendingShadowAllocationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingShadowAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending shadow allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> PendingShadowAllocation:
        return PendingShadowAllocation(
            code=self.code,
            label=self.label,
            approved=self.approved,
            version=self.version,
            reviewer=self.reviewer,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_shadow_allocation(code: str, label: str) -> PendingShadowAllocation:
    """Starts a pending shadow allocation in status idle."""
    return PendingShadowAllocation(
        code=code,
        label=label,
        approved=False,
        version=0,
        reviewer="",
        column="",
        status=PendingShadowAllocationStatus.IDLE,
    )


class PendingShadowAllocationRule(Protocol):
    """A rule a pending shadow allocation must pass. Check returns its problems, or none."""

    def check(self, item: PendingShadowAllocation) -> list[str]: ...


@dataclass
class PendingShadowAllocationRequiredReviewerRule:
    message: str

    def check(self, item: PendingShadowAllocation) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingShadowAllocationRequiredCodeRule:
    message: str

    def check(self, item: PendingShadowAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingShadowAllocationColumnLengthRule:
    max_length: int

    def check(self, item: PendingShadowAllocation) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingShadowAllocationValidator:
    """Runs every rule of a pending shadow allocation."""

    rules: list[PendingShadowAllocationRule]

    def validate(self, item: PendingShadowAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingShadowAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingShadowAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_shadow_allocation_validator() -> PendingShadowAllocationValidator:
    return PendingShadowAllocationValidator(
        rules=[PendingShadowAllocationRequiredReviewerRule(message="pending shadow allocation needs this field"), PendingShadowAllocationRequiredCodeRule(message="pending shadow allocation needs an entry"), PendingShadowAllocationColumnLengthRule(max_length=3600)],
    )


class PendingShadowAllocationStore(Protocol):
    """Keeps pending shadow allocations by code."""

    def find(self, code: str) -> PendingShadowAllocation | None: ...

    def save(self, item: PendingShadowAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingShadowAllocation]: ...


@dataclass
class MemoryPendingShadowAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingShadowAllocation]
    order: list[str]

    def find(self, code: str) -> PendingShadowAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingShadowAllocation) -> None:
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

    def list(self) -> list[PendingShadowAllocation]:
        out: list[PendingShadowAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_shadow_allocation_store() -> PendingShadowAllocationStore:
    return MemoryPendingShadowAllocationStore(items={}, order=[])


@dataclass
class CachedPendingShadowAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingShadowAllocationStore
    entries: dict[str, PendingShadowAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingShadowAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingShadowAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingShadowAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingShadowAllocation]:
        return self.inner.list()


def new_cached_pending_shadow_allocation_store(
    inner: MemoryPendingShadowAllocationStore,
    ttl: int,
    clock: Clock,
) -> PendingShadowAllocationStore:
    return CachedPendingShadowAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingShadowAllocationQuery:
    """Selects pending shadow allocations. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingShadowAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingShadowAllocation]) -> list[PendingShadowAllocation]:
        matched: list[PendingShadowAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_shadow_allocations(
    store: PendingShadowAllocationStore,
    query: PendingShadowAllocationQuery,
) -> list[PendingShadowAllocation]:
    return query.apply(store.list())


class PendingShadowAllocationAdjuster(Protocol):
    """One step of the pending shadow allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingShadowAllocation, value: float) -> float: ...


@dataclass
class PercentPendingShadowAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingShadowAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelPendingShadowAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingShadowAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingShadowAllocationVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: PendingShadowAllocation, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CapPendingShadowAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingShadowAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingShadowAllocationEngine:
    """Runs the pending shadow allocation steps in order and keeps a trace of each."""

    steps: list[PendingShadowAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingShadowAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingShadowAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_shadow_allocation_engine() -> PendingShadowAllocationEngine:
    return PendingShadowAllocationEngine(
        steps=[PercentPendingShadowAllocationAdjuster(percent=5.2), LabelPendingShadowAllocationAdjuster(factors={"north": 1.01, "east": 0.72, "south": 0.87}), PendingShadowAllocationVersionOffsetAdjuster(weight=1.2), CapPendingShadowAllocationAdjuster(cap=15291.0)],
        trace=[],
        floor=2.7,
        ceiling=43250.5,
    )


@dataclass
class PendingShadowAllocationView:
    """How screens and exports show a pending shadow allocation."""

    code: str
    label: str
    approved: str
    version_text: str
    reviewer: str
    column: str
    status_label: str


def to_pending_shadow_allocation_view(item: PendingShadowAllocation) -> PendingShadowAllocationView:
    return PendingShadowAllocationView(
        code=truncate(item.code, 80),
        label=item.label,
        approved=f"{item.approved}",
        version_text=str(item.version),
        reviewer=item.reviewer,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_pending_shadow_allocation_views(items: list[PendingShadowAllocation]) -> list[PendingShadowAllocationView]:
    views: list[PendingShadowAllocationView] = []
    for item in items:
        views.append(to_pending_shadow_allocation_view(item))
    return views


def sum_pending_shadow_allocation_view(view: PendingShadowAllocationView) -> float:
    parsed_version = int(view.version_text)
    return float(parsed_version)


@dataclass
class PendingShadowAllocationDesk:
    """Moves pending shadow allocations through their life cycle and keeps a journal of what it did."""

    store: PendingShadowAllocationStore
    validator: PendingShadowAllocationValidator
    clock: Clock
    journal: list[str]
    engine: PendingShadowAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending shadow allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingShadowAllocationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending shadow allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingShadowAllocationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending shadow allocation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_pending_shadow_allocation_desk(
    store: PendingShadowAllocationStore,
    clock: Clock,
) -> PendingShadowAllocationDesk:
    return PendingShadowAllocationDesk(
        store=store,
        validator=default_pending_shadow_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_shadow_allocation_engine(),
    )


def normalize_pending_shadow_allocation_code(code: str) -> str:
    """Puts a pending shadow allocation code in its canonical PSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSA-"):
        return clean
    return f"PSA-{clean.replace(' ', '-')}"


def pending_shadow_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54504.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54504.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_pending_shadow_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-shadow-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_deployment_summaries_for_allocation(items: list[StrictDeploymentSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_pending_shadow_allocations_from_summary(
    items: list[StrictDeploymentSummary],
) -> list[PendingShadowAllocation]:
    out: list[PendingShadowAllocation] = []
    for item in items:
        derived = new_pending_shadow_allocation(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_pending_shadow_allocation(item: PendingShadowAllocation) -> str:
    return batched_deployment_policy_bucket(item.measured_value())
