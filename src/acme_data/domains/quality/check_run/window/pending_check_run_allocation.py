"""Pending check run allocations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingCheckRunAllocationStatus(StrEnum):
    """Where a pending check run allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingCheckRunAllocation:
    """One pending check run allocation, with what the planners need to act on it."""

    code: str
    name: str
    weight: float
    capacity: int
    locale: str
    attributes: dict[str, str]
    dataset_id: str
    batch_size: int
    rate: float
    budget: float
    status: PendingCheckRunAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCheckRunAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingCheckRunAllocationStatus) -> bool:
        match self.status:
            case PendingCheckRunAllocationStatus.PROPOSED:
                match next_:
                    case PendingCheckRunAllocationStatus.APPROVED | PendingCheckRunAllocationStatus.REJECTED:
                        return True
                return False
            case PendingCheckRunAllocationStatus.APPROVED:
                match next_:
                    case PendingCheckRunAllocationStatus.WITHDRAWN:
                        return True
                return False
            case PendingCheckRunAllocationStatus.REJECTED:
                return next_ == PendingCheckRunAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingCheckRunAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending check run allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending check run allocation'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.weight + float(self.capacity), 2)

    def copy(self) -> PendingCheckRunAllocation:
        return PendingCheckRunAllocation(
            code=self.code,
            name=self.name,
            weight=self.weight,
            capacity=self.capacity,
            locale=self.locale,
            attributes=self.attributes,
            dataset_id=self.dataset_id,
            batch_size=self.batch_size,
            rate=self.rate,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_check_run_allocation(code: str, name: str) -> PendingCheckRunAllocation:
    """Starts a pending check run allocation in status proposed."""
    return PendingCheckRunAllocation(
        code=code,
        name=name,
        weight=0.0,
        capacity=0,
        locale="",
        attributes={},
        dataset_id="",
        batch_size=0,
        rate=0.0,
        budget=0.0,
        status=PendingCheckRunAllocationStatus.PROPOSED,
    )


class PendingCheckRunAllocationRule(Protocol):
    """A rule a pending check run allocation must pass. Check returns its problems, or none."""

    def check(self, item: PendingCheckRunAllocation) -> list[str]: ...


@dataclass
class PendingCheckRunAllocationDatasetIdLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunAllocation) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunAllocationRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingCheckRunAllocation) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class PendingCheckRunAllocationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PendingCheckRunAllocation) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCheckRunAllocationCodeLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunAllocationRequiredLocaleRule:
    message: str

    def check(self, item: PendingCheckRunAllocation) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCheckRunAllocationValidator:
    """Runs every rule of a pending check run allocation."""

    rules: list[PendingCheckRunAllocationRule]

    def validate(self, item: PendingCheckRunAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingCheckRunAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCheckRunAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_check_run_allocation_validator() -> PendingCheckRunAllocationValidator:
    return PendingCheckRunAllocationValidator(
        rules=[PendingCheckRunAllocationDatasetIdLengthRule(max_length=120), PendingCheckRunAllocationRateRangeRule(min=0.0, max=2624.2), PendingCheckRunAllocationBatchSizeRangeRule(min=16, max=32), PendingCheckRunAllocationCodeLengthRule(max_length=86400), PendingCheckRunAllocationRequiredLocaleRule(message="pending check run allocation needs a value")],
    )


class PendingCheckRunAllocationStore(Protocol):
    """Keeps pending check run allocations by code."""

    def find(self, code: str) -> PendingCheckRunAllocation | None: ...

    def save(self, item: PendingCheckRunAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCheckRunAllocation]: ...


@dataclass
class MemoryPendingCheckRunAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCheckRunAllocation]
    order: list[str]

    def find(self, code: str) -> PendingCheckRunAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCheckRunAllocation) -> None:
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

    def list(self) -> list[PendingCheckRunAllocation]:
        out: list[PendingCheckRunAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_check_run_allocation_store() -> PendingCheckRunAllocationStore:
    return MemoryPendingCheckRunAllocationStore(items={}, order=[])


@dataclass
class CachedPendingCheckRunAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCheckRunAllocationStore
    entries: dict[str, PendingCheckRunAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCheckRunAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCheckRunAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCheckRunAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCheckRunAllocation]:
        return self.inner.list()


def new_cached_pending_check_run_allocation_store(
    inner: MemoryPendingCheckRunAllocationStore,
    ttl: int,
    clock: Clock,
) -> PendingCheckRunAllocationStore:
    return CachedPendingCheckRunAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingCheckRunAllocationQuery:
    """Selects pending check run allocations. Empty fields match all."""

    locale: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCheckRunAllocation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCheckRunAllocation]) -> list[PendingCheckRunAllocation]:
        matched: list[PendingCheckRunAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_check_run_allocations(
    store: PendingCheckRunAllocationStore,
    query: PendingCheckRunAllocationQuery,
) -> list[PendingCheckRunAllocation]:
    return query.apply(store.list())


class PendingCheckRunAllocationModifier(Protocol):
    """One step of the pending check run allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingCheckRunAllocation, value: float) -> float: ...


@dataclass
class TieredPendingCheckRunAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingCheckRunAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocalePendingCheckRunAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PendingCheckRunAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPendingCheckRunAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingCheckRunAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingCheckRunAllocationEngine:
    """Runs the pending check run allocation steps in order and keeps a trace of each."""

    steps: list[PendingCheckRunAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingCheckRunAllocation) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingCheckRunAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_check_run_allocation_engine(flags: Registry) -> PendingCheckRunAllocationEngine:
    return PendingCheckRunAllocationEngine(
        steps=[TieredPendingCheckRunAllocationAdjuster(bounds=[59.0, 2145.0, 3945.0, 9096.0], rates=[1.06, 0.95, 1.0, 0.82]), LocalePendingCheckRunAllocationAdjuster(factors={"online": 1.33, "central": 1.2, "south": 0.79}), FlaggedPendingCheckRunAllocationAdjuster(flags=flags, flag="pending-check-run-allocation-pending", percent=-2.9)],
        trace=[],
        floor=3.4,
        ceiling=12213.7,
    )


@dataclass
class PendingCheckRunAllocationView:
    """How screens and exports show a pending check run allocation."""

    code: str
    name_text: str
    weight_text: str
    capacity: str
    locale_text: str
    dataset_id: str
    batch_size: str
    rate_text: str
    budget: str
    status_label: str


def to_pending_check_run_allocation_view(item: PendingCheckRunAllocation) -> PendingCheckRunAllocationView:
    return PendingCheckRunAllocationView(
        code=item.code,
        name_text=item.name,
        weight_text=format(item.weight, ".2f"),
        capacity=str(item.capacity),
        locale_text=item.locale,
        dataset_id=truncate(item.dataset_id, 40),
        batch_size=str(item.batch_size),
        rate_text=format(item.rate, ".2f"),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_check_run_allocation_views(
    items: list[PendingCheckRunAllocation],
) -> list[PendingCheckRunAllocationView]:
    views: list[PendingCheckRunAllocationView] = []
    for item in items:
        views.append(to_pending_check_run_allocation_view(item))
    return views


def sum_pending_check_run_allocation_view(view: PendingCheckRunAllocationView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_capacity = int(view.capacity)
    parsed_batch_size = int(view.batch_size)
    return parsed_weight + float(parsed_capacity) + float(parsed_batch_size)


@dataclass
class PendingCheckRunAllocationCoordinator:
    """Moves pending check run allocations through their life cycle and keeps a journal of what it did."""

    store: PendingCheckRunAllocationStore
    validator: PendingCheckRunAllocationValidator
    clock: Clock
    journal: list[str]
    engine: PendingCheckRunAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingCheckRunAllocationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingCheckRunAllocationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending check run allocation {code} not found")
        result = self.engine.compute(item)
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


def new_pending_check_run_allocation_coordinator(
    store: PendingCheckRunAllocationStore,
    clock: Clock,
    flags: Registry,
) -> PendingCheckRunAllocationCoordinator:
    return PendingCheckRunAllocationCoordinator(
        store=store,
        validator=default_pending_check_run_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_check_run_allocation_engine(flags),
    )


def classify_pending_check_run_allocation(score: float) -> str:
    """Names the band a pending check run allocation score falls in."""
    if score < 31.8:
        return "critical"
    if score < 33.3:
        return "low"
    if score < 67.5:
        return "high"
    return "medium"


def probe_pending_check_run_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-check-run-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
