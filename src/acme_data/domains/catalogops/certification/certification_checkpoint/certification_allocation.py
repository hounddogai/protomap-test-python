"""Certification allocations: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.targets.fallback_tag_policy_target import (
    FallbackTagPolicyTarget,
    fallback_tag_policy_target_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class CertificationAllocationStatus(StrEnum):
    """Where a certification allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CertificationAllocation:
    """A certification allocation. Its code is unique within a tenant."""

    code: str
    name: str
    amount: float
    currency: str
    accuracy: float
    contact_email: str
    null_ratio: float
    row_count: int
    owner_team: str
    status: CertificationAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CertificationAllocationStatus) -> bool:
        match self.status:
            case CertificationAllocationStatus.DRAFT:
                match next_:
                    case CertificationAllocationStatus.SUSPENDED:
                        return True
                return False
            case CertificationAllocationStatus.PENDING:
                match next_:
                    case CertificationAllocationStatus.CLOSED:
                        return True
                return False
            case CertificationAllocationStatus.ACTIVE:
                return next_ == CertificationAllocationStatus.CLOSED
            case CertificationAllocationStatus.SUSPENDED:
                match next_:
                    case CertificationAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'certification allocation'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.row_count) * self.null_ratio, 2)

    def copy(self) -> CertificationAllocation:
        return CertificationAllocation(
            code=self.code,
            name=self.name,
            amount=self.amount,
            currency=self.currency,
            accuracy=self.accuracy,
            contact_email=self.contact_email,
            null_ratio=self.null_ratio,
            row_count=self.row_count,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_certification_allocation(code: str, name: str) -> CertificationAllocation:
    """Starts a certification allocation in status draft."""
    return CertificationAllocation(
        code=code,
        name=name,
        amount=0.0,
        currency="",
        accuracy=0.0,
        contact_email="",
        null_ratio=0.0,
        row_count=0,
        owner_team="",
        status=CertificationAllocationStatus.DRAFT,
    )


class CertificationAllocationRule(Protocol):
    """A rule a certification allocation must pass. Check returns its problems, or none."""

    def check(self, item: CertificationAllocation) -> list[str]: ...


@dataclass
class CertificationAllocationRequiredCodeRule:
    message: str

    def check(self, item: CertificationAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationAllocationAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CertificationAllocation) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationAllocationNameLengthRule:
    max_length: int

    def check(self, item: CertificationAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationAllocationContactEmailLengthRule:
    max_length: int

    def check(self, item: CertificationAllocation) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationAllocationValidator:
    """Runs every rule of a certification allocation."""

    rules: list[CertificationAllocationRule]

    def validate(self, item: CertificationAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_allocation_validator() -> CertificationAllocationValidator:
    return CertificationAllocationValidator(
        rules=[CertificationAllocationRequiredCodeRule(message="certification allocation needs an entry"), CertificationAllocationAccuracyRangeRule(min=2.1, max=65.9), CertificationAllocationNameLengthRule(max_length=64), CertificationAllocationContactEmailLengthRule(max_length=80)],
    )


class CertificationAllocationStore(Protocol):
    """Keeps certification allocations by code."""

    def find(self, code: str) -> CertificationAllocation | None: ...

    def save(self, item: CertificationAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationAllocation]: ...


@dataclass
class MemoryCertificationAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationAllocation]
    order: list[str]

    def find(self, code: str) -> CertificationAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationAllocation) -> None:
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

    def list(self) -> list[CertificationAllocation]:
        out: list[CertificationAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_allocation_store() -> CertificationAllocationStore:
    return MemoryCertificationAllocationStore(items={}, order=[])


@dataclass
class CachedCertificationAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationAllocationStore
    entries: dict[str, CertificationAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationAllocation]:
        return self.inner.list()


def new_cached_certification_allocation_store(
    inner: MemoryCertificationAllocationStore,
    ttl: int,
    clock: Clock,
) -> CertificationAllocationStore:
    return CachedCertificationAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationAllocationQuery:
    """Selects certification allocations. Empty fields match all."""

    owner_team: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationAllocation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationAllocation]) -> list[CertificationAllocation]:
        matched: list[CertificationAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_allocations(
    store: CertificationAllocationStore,
    query: CertificationAllocationQuery,
) -> list[CertificationAllocation]:
    return query.apply(store.list())


@dataclass
class CertificationAllocationManager:
    """Moves certification allocations through their life cycle and keeps a journal of what it did."""

    store: CertificationAllocationStore
    validator: CertificationAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationAllocationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_certification_allocation_manager(
    store: CertificationAllocationStore,
    clock: Clock,
) -> CertificationAllocationManager:
    return CertificationAllocationManager(
        store=store,
        validator=default_certification_allocation_validator(),
        clock=clock,
        journal=[],
    )


def classify_certification_allocation(score: float) -> str:
    """Names the band a certification allocation score falls in."""
    if score < 19.1:
        return "critical"
    if score < 77.8:
        return "medium"
    return "ok"


def merge_certification_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_tag_policy_targets_for_allocation(items: list[FallbackTagPolicyTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_certification_allocations_from_target(
    items: list[FallbackTagPolicyTarget],
) -> list[CertificationAllocation]:
    out: list[CertificationAllocation] = []
    for item in items:
        derived = new_certification_allocation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_certification_allocation(item: CertificationAllocation) -> str:
    return fallback_tag_policy_target_bucket(item.net_total())
