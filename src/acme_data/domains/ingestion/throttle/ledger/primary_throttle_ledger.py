"""Primary throttle ledgers: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.allocation.mapping_allocation import (
    MappingAllocation,
    classify_mapping_allocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryThrottleLedgerStatus(StrEnum):
    """Where a primary throttle ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryThrottleLedger:
    """The record of a primary throttle ledger and its current status."""

    code: str
    name: str
    category: str
    budget: float
    ceiling: float
    attempts: int
    weight: float
    status: PrimaryThrottleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryThrottleLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryThrottleLedgerStatus) -> bool:
        match self.status:
            case PrimaryThrottleLedgerStatus.OPEN:
                match next_:
                    case PrimaryThrottleLedgerStatus.RESOLVED | PrimaryThrottleLedgerStatus.ARCHIVED:
                        return True
                return False
            case PrimaryThrottleLedgerStatus.IN_REVIEW:
                return next_ == PrimaryThrottleLedgerStatus.RESOLVED or next_ == PrimaryThrottleLedgerStatus.ARCHIVED
            case PrimaryThrottleLedgerStatus.RESOLVED:
                match next_:
                    case PrimaryThrottleLedgerStatus.ARCHIVED:
                        return True
                return False
            case PrimaryThrottleLedgerStatus.REOPENED:
                return next_ == PrimaryThrottleLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryThrottleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary throttle ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_load(self) -> float:
        return round(self.budget - float(self.attempts), 2)

    def copy(self) -> PrimaryThrottleLedger:
        return PrimaryThrottleLedger(
            code=self.code,
            name=self.name,
            category=self.category,
            budget=self.budget,
            ceiling=self.ceiling,
            attempts=self.attempts,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_throttle_ledger(code: str, name: str) -> PrimaryThrottleLedger:
    """Starts a primary throttle ledger in status open."""
    return PrimaryThrottleLedger(
        code=code,
        name=name,
        category="",
        budget=0.0,
        ceiling=0.0,
        attempts=0,
        weight=0.0,
        status=PrimaryThrottleLedgerStatus.OPEN,
    )


class PrimaryThrottleLedgerRule(Protocol):
    """A rule a primary throttle ledger must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryThrottleLedger) -> list[str]: ...


@dataclass
class PrimaryThrottleLedgerCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryThrottleLedger) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryThrottleLedgerAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryThrottleLedger) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryThrottleLedgerRequiredCategoryRule:
    message: str

    def check(self, item: PrimaryThrottleLedger) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryThrottleLedgerCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryThrottleLedger) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryThrottleLedgerWeightRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryThrottleLedger) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class PrimaryThrottleLedgerRequiredCodeRule:
    message: str

    def check(self, item: PrimaryThrottleLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryThrottleLedgerValidator:
    """Runs every rule of a primary throttle ledger."""

    rules: list[PrimaryThrottleLedgerRule]

    def validate(self, item: PrimaryThrottleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryThrottleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryThrottleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_throttle_ledger_validator() -> PrimaryThrottleLedgerValidator:
    return PrimaryThrottleLedgerValidator(
        rules=[PrimaryThrottleLedgerCeilingRangeRule(min=4.1, max=3030.9), PrimaryThrottleLedgerAttemptsRangeRule(min=80, max=86400), PrimaryThrottleLedgerRequiredCategoryRule(message="primary throttle ledger needs a value"), PrimaryThrottleLedgerCategoryLengthRule(max_length=86400), PrimaryThrottleLedgerWeightRangeRule(min=9.4, max=1589.5), PrimaryThrottleLedgerRequiredCodeRule(message="primary throttle ledger needs a value")],
    )


class PrimaryThrottleLedgerStore(Protocol):
    """Keeps primary throttle ledgers by code."""

    def find(self, code: str) -> PrimaryThrottleLedger | None: ...

    def save(self, item: PrimaryThrottleLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryThrottleLedger]: ...


@dataclass
class MemoryPrimaryThrottleLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryThrottleLedger]
    order: list[str]

    def find(self, code: str) -> PrimaryThrottleLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryThrottleLedger) -> None:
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

    def list(self) -> list[PrimaryThrottleLedger]:
        out: list[PrimaryThrottleLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_throttle_ledger_store() -> PrimaryThrottleLedgerStore:
    return MemoryPrimaryThrottleLedgerStore(items={}, order=[])


@dataclass
class CachedPrimaryThrottleLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryThrottleLedgerStore
    entries: dict[str, PrimaryThrottleLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryThrottleLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryThrottleLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryThrottleLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryThrottleLedger]:
        return self.inner.list()


def new_cached_primary_throttle_ledger_store(
    inner: MemoryPrimaryThrottleLedgerStore,
    ttl: int,
    clock: Clock,
) -> PrimaryThrottleLedgerStore:
    return CachedPrimaryThrottleLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryThrottleLedgerQuery:
    """Selects primary throttle ledgers. Empty fields match all."""

    category: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryThrottleLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryThrottleLedger]) -> list[PrimaryThrottleLedger]:
        matched: list[PrimaryThrottleLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_throttle_ledgers(
    store: PrimaryThrottleLedgerStore,
    query: PrimaryThrottleLedgerQuery,
) -> list[PrimaryThrottleLedger]:
    return query.apply(store.list())


@dataclass
class PrimaryThrottleLedgerCoordinator:
    """Moves primary throttle ledgers through their life cycle and keeps a journal of what it did."""

    store: PrimaryThrottleLedgerStore
    validator: PrimaryThrottleLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary throttle ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryThrottleLedgerStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary throttle ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryThrottleLedgerStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_primary_throttle_ledger_coordinator(
    store: PrimaryThrottleLedgerStore,
    clock: Clock,
) -> PrimaryThrottleLedgerCoordinator:
    return PrimaryThrottleLedgerCoordinator(
        store=store,
        validator=default_primary_throttle_ledger_validator(),
        clock=clock,
        journal=[],
    )


def classify_primary_throttle_ledger(score: float) -> str:
    """Names the band a primary throttle ledger score falls in."""
    if score < 22.5:
        return "ok"
    if score < 23.9:
        return "elevated"
    if score < 42.8:
        return "minimal"
    if score < 76.0:
        return "critical"
    return "low"


def primary_throttle_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75818.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75818.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_throttle_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_throttle_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-throttle-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_mapping_allocations_for_ledger(items: list[MappingAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_primary_throttle_ledgers_from_allocation(items: list[MappingAllocation]) -> list[PrimaryThrottleLedger]:
    out: list[PrimaryThrottleLedger] = []
    for item in items:
        derived = new_primary_throttle_ledger(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_primary_throttle_ledger(item: PrimaryThrottleLedger) -> str:
    return classify_mapping_allocation(item.net_load())
