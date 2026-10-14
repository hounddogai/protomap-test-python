"""Primary consumer lag allocations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryConsumerLagAllocationStatus(StrEnum):
    """Where a primary consumer lag allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryConsumerLagAllocation:
    """One primary consumer lag allocation, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    active: bool
    ceiling: float
    status: PrimaryConsumerLagAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsumerLagAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsumerLagAllocationStatus) -> bool:
        match self.status:
            case PrimaryConsumerLagAllocationStatus.PROPOSED:
                match next_:
                    case PrimaryConsumerLagAllocationStatus.APPROVED | PrimaryConsumerLagAllocationStatus.REJECTED:
                        return True
                return False
            case PrimaryConsumerLagAllocationStatus.APPROVED:
                match next_:
                    case PrimaryConsumerLagAllocationStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryConsumerLagAllocationStatus.REJECTED:
                return next_ == PrimaryConsumerLagAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryConsumerLagAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consumer lag allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary consumer lag allocation'} {self.code}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> PrimaryConsumerLagAllocation:
        return PrimaryConsumerLagAllocation(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            active=self.active,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_consumer_lag_allocation(code: str, name: str) -> PrimaryConsumerLagAllocation:
    """Starts a primary consumer lag allocation in status proposed."""
    return PrimaryConsumerLagAllocation(
        code=code,
        name=name,
        pinned=False,
        active=False,
        ceiling=0.0,
        status=PrimaryConsumerLagAllocationStatus.PROPOSED,
    )


class PrimaryConsumerLagAllocationRule(Protocol):
    """A rule a primary consumer lag allocation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsumerLagAllocation) -> list[str]: ...


@dataclass
class PrimaryConsumerLagAllocationCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConsumerLagAllocation) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConsumerLagAllocationNameLengthRule:
    max_length: int

    def check(self, item: PrimaryConsumerLagAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsumerLagAllocationRequiredCodeRule:
    message: str

    def check(self, item: PrimaryConsumerLagAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsumerLagAllocationValidator:
    """Runs every rule of a primary consumer lag allocation."""

    rules: list[PrimaryConsumerLagAllocationRule]

    def validate(self, item: PrimaryConsumerLagAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryConsumerLagAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsumerLagAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consumer_lag_allocation_validator() -> PrimaryConsumerLagAllocationValidator:
    return PrimaryConsumerLagAllocationValidator(
        rules=[PrimaryConsumerLagAllocationCeilingRangeRule(min=8.3, max=2963.9), PrimaryConsumerLagAllocationNameLengthRule(max_length=1000), PrimaryConsumerLagAllocationRequiredCodeRule(message="primary consumer lag allocation needs this field")],
    )


class PrimaryConsumerLagAllocationStore(Protocol):
    """Keeps primary consumer lag allocations by code."""

    def find(self, code: str) -> PrimaryConsumerLagAllocation | None: ...

    def save(self, item: PrimaryConsumerLagAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsumerLagAllocation]: ...


@dataclass
class MemoryPrimaryConsumerLagAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsumerLagAllocation]
    order: list[str]

    def find(self, code: str) -> PrimaryConsumerLagAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsumerLagAllocation) -> None:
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

    def list(self) -> list[PrimaryConsumerLagAllocation]:
        out: list[PrimaryConsumerLagAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consumer_lag_allocation_store() -> PrimaryConsumerLagAllocationStore:
    return MemoryPrimaryConsumerLagAllocationStore(items={}, order=[])


@dataclass
class CachedPrimaryConsumerLagAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsumerLagAllocationStore
    entries: dict[str, PrimaryConsumerLagAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsumerLagAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsumerLagAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsumerLagAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsumerLagAllocation]:
        return self.inner.list()


def new_cached_primary_consumer_lag_allocation_store(
    inner: MemoryPrimaryConsumerLagAllocationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsumerLagAllocationStore:
    return CachedPrimaryConsumerLagAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsumerLagAllocationQuery:
    """Selects primary consumer lag allocations. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsumerLagAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsumerLagAllocation]) -> list[PrimaryConsumerLagAllocation]:
        matched: list[PrimaryConsumerLagAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consumer_lag_allocations(
    store: PrimaryConsumerLagAllocationStore,
    query: PrimaryConsumerLagAllocationQuery,
) -> list[PrimaryConsumerLagAllocation]:
    return query.apply(store.list())


@dataclass
class PrimaryConsumerLagAllocationView:
    """How screens and exports show a primary consumer lag allocation."""

    code: str
    name: str
    pinned: str
    active_text: str
    ceiling: str
    status_label: str


def to_primary_consumer_lag_allocation_view(item: PrimaryConsumerLagAllocation) -> PrimaryConsumerLagAllocationView:
    return PrimaryConsumerLagAllocationView(
        code=item.code,
        name=truncate(item.name, 64),
        pinned=f"{item.pinned}",
        active_text=f"{item.active}",
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_consumer_lag_allocation_views(
    items: list[PrimaryConsumerLagAllocation],
) -> list[PrimaryConsumerLagAllocationView]:
    views: list[PrimaryConsumerLagAllocationView] = []
    for item in items:
        views.append(to_primary_consumer_lag_allocation_view(item))
    return views


def sum_primary_consumer_lag_allocation_view(view: PrimaryConsumerLagAllocationView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class PrimaryConsumerLagAllocationDesk:
    """Moves primary consumer lag allocations through their life cycle and keeps a journal of what it did."""

    store: PrimaryConsumerLagAllocationStore
    validator: PrimaryConsumerLagAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consumer lag allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryConsumerLagAllocationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consumer lag allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryConsumerLagAllocationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_primary_consumer_lag_allocation_desk(
    store: PrimaryConsumerLagAllocationStore,
    clock: Clock,
) -> PrimaryConsumerLagAllocationDesk:
    return PrimaryConsumerLagAllocationDesk(
        store=store,
        validator=default_primary_consumer_lag_allocation_validator(),
        clock=clock,
        journal=[],
    )


def primary_consumer_lag_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83214.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83214.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_consumer_lag_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-consumer-lag-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
