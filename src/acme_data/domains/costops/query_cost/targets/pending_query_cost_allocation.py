"""Pending query cost allocations: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingQueryCostAllocationStatus(StrEnum):
    """Where a pending query cost allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingQueryCostAllocation:
    """One pending query cost allocation, with what the planners need to act on it."""

    code: str
    title: str
    attempts: int
    maximum: float
    accuracy: float
    status: PendingQueryCostAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryCostAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryCostAllocationStatus) -> bool:
        match self.status:
            case PendingQueryCostAllocationStatus.PLANNED:
                return next_ == PendingQueryCostAllocationStatus.IN_PROGRESS or next_ == PendingQueryCostAllocationStatus.COMPLETED
            case PendingQueryCostAllocationStatus.SCHEDULED:
                return next_ == PendingQueryCostAllocationStatus.COMPLETED or next_ == PendingQueryCostAllocationStatus.CANCELLED
            case PendingQueryCostAllocationStatus.IN_PROGRESS:
                return next_ == PendingQueryCostAllocationStatus.CANCELLED
            case PendingQueryCostAllocationStatus.COMPLETED:
                return next_ == PendingQueryCostAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: PendingQueryCostAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query cost allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(self.maximum - float(self.attempts), 2)

    def copy(self) -> PendingQueryCostAllocation:
        return PendingQueryCostAllocation(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            maximum=self.maximum,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_query_cost_allocation(code: str, title: str) -> PendingQueryCostAllocation:
    """Starts a pending query cost allocation in status planned."""
    return PendingQueryCostAllocation(
        code=code,
        title=title,
        attempts=0,
        maximum=0.0,
        accuracy=0.0,
        status=PendingQueryCostAllocationStatus.PLANNED,
    )


class PendingQueryCostAllocationRule(Protocol):
    """A rule a pending query cost allocation must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryCostAllocation) -> list[str]: ...


@dataclass
class PendingQueryCostAllocationAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PendingQueryCostAllocation) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class PendingQueryCostAllocationRequiredTitleRule:
    message: str

    def check(self, item: PendingQueryCostAllocation) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryCostAllocationCodeLengthRule:
    max_length: int

    def check(self, item: PendingQueryCostAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingQueryCostAllocationAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingQueryCostAllocation) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class PendingQueryCostAllocationValidator:
    """Runs every rule of a pending query cost allocation."""

    rules: list[PendingQueryCostAllocationRule]

    def validate(self, item: PendingQueryCostAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingQueryCostAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryCostAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_cost_allocation_validator() -> PendingQueryCostAllocationValidator:
    return PendingQueryCostAllocationValidator(
        rules=[PendingQueryCostAllocationAttemptsRangeRule(min=16, max=120), PendingQueryCostAllocationRequiredTitleRule(message="pending query cost allocation needs this field"), PendingQueryCostAllocationCodeLengthRule(max_length=120), PendingQueryCostAllocationAccuracyRangeRule(min=1.2, max=3652.0)],
    )


class PendingQueryCostAllocationStore(Protocol):
    """Keeps pending query cost allocations by code."""

    def find(self, code: str) -> PendingQueryCostAllocation | None: ...

    def save(self, item: PendingQueryCostAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryCostAllocation]: ...


@dataclass
class MemoryPendingQueryCostAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryCostAllocation]
    order: list[str]

    def find(self, code: str) -> PendingQueryCostAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryCostAllocation) -> None:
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

    def list(self) -> list[PendingQueryCostAllocation]:
        out: list[PendingQueryCostAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_cost_allocation_store() -> PendingQueryCostAllocationStore:
    return MemoryPendingQueryCostAllocationStore(items={}, order=[])


@dataclass
class CachedPendingQueryCostAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryCostAllocationStore
    entries: dict[str, PendingQueryCostAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryCostAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryCostAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryCostAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryCostAllocation]:
        return self.inner.list()


def new_cached_pending_query_cost_allocation_store(
    inner: MemoryPendingQueryCostAllocationStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryCostAllocationStore:
    return CachedPendingQueryCostAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryCostAllocationQuery:
    """Selects pending query cost allocations. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryCostAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryCostAllocation]) -> list[PendingQueryCostAllocation]:
        matched: list[PendingQueryCostAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_cost_allocations(
    store: PendingQueryCostAllocationStore,
    query: PendingQueryCostAllocationQuery,
) -> list[PendingQueryCostAllocation]:
    return query.apply(store.list())


class PendingQueryCostAllocationFactor(Protocol):
    """One step of the pending query cost allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryCostAllocation, value: float) -> float: ...


@dataclass
class TitlePendingQueryCostAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingQueryCostAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingQueryCostAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingQueryCostAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingQueryCostAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingQueryCostAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingQueryCostAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingQueryCostAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingQueryCostAllocationEngine:
    """Runs the pending query cost allocation steps in order and keeps a trace of each."""

    steps: list[PendingQueryCostAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingQueryCostAllocation) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[PendingQueryCostAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_query_cost_allocation_engine() -> PendingQueryCostAllocationEngine:
    return PendingQueryCostAllocationEngine(
        steps=[TitlePendingQueryCostAllocationAdjuster(factors={"east": 1.38, "retail": 1.14, "south": 1.25}), MinimumPendingQueryCostAllocationAdjuster(minimum=18.0), TieredPendingQueryCostAllocationAdjuster(bounds=[121.0, 3924.0, 6395.0], rates=[0.84, 0.89, 1.08]), CapPendingQueryCostAllocationAdjuster(cap=25407.0)],
        trace=[],
        floor=3.1,
        ceiling=67815.6,
    )


@dataclass
class PendingQueryCostAllocationView:
    """How screens and exports show a pending query cost allocation."""

    code: str
    title: str
    attempts_text: str
    maximum: str
    accuracy_text: str
    status_label: str


def to_pending_query_cost_allocation_view(item: PendingQueryCostAllocation) -> PendingQueryCostAllocationView:
    return PendingQueryCostAllocationView(
        code=item.code,
        title=item.title,
        attempts_text=str(item.attempts),
        maximum=format(item.maximum, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_query_cost_allocation_views(
    items: list[PendingQueryCostAllocation],
) -> list[PendingQueryCostAllocationView]:
    views: list[PendingQueryCostAllocationView] = []
    for item in items:
        views.append(to_pending_query_cost_allocation_view(item))
    return views


def sum_pending_query_cost_allocation_view(view: PendingQueryCostAllocationView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_maximum = float(view.maximum)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_attempts) + parsed_maximum + parsed_accuracy


@dataclass
class PendingQueryCostAllocationCoordinator:
    """Moves pending query cost allocations through their life cycle and keeps a journal of what it did."""

    store: PendingQueryCostAllocationStore
    validator: PendingQueryCostAllocationValidator
    clock: Clock
    journal: list[str]
    engine: PendingQueryCostAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query cost allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryCostAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query cost allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryCostAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query cost allocation {code} not found")
        result = self.engine.evaluate(item)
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


def new_pending_query_cost_allocation_coordinator(
    store: PendingQueryCostAllocationStore,
    clock: Clock,
) -> PendingQueryCostAllocationCoordinator:
    return PendingQueryCostAllocationCoordinator(
        store=store,
        validator=default_pending_query_cost_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_query_cost_allocation_engine(),
    )


def pending_query_cost_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12017.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12017.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_pending_query_cost_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-query-cost-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
