"""Primary steward allocations: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryStewardAllocationStatus(StrEnum):
    """Where a primary steward allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryStewardAllocation:
    """The record of a primary steward allocation and its current status."""

    code: str
    title: str
    created_at: int
    bytes_scanned: int
    currency: str
    budget: float
    approved: bool
    checksum: str
    reviewer: str
    owner_team: str
    status: PrimaryStewardAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryStewardAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryStewardAllocationStatus) -> bool:
        match self.status:
            case PrimaryStewardAllocationStatus.OPEN:
                match next_:
                    case PrimaryStewardAllocationStatus.RESOLVED | PrimaryStewardAllocationStatus.ARCHIVED:
                        return True
                return False
            case PrimaryStewardAllocationStatus.IN_REVIEW:
                match next_:
                    case PrimaryStewardAllocationStatus.RESOLVED | PrimaryStewardAllocationStatus.REOPENED:
                        return True
                return False
            case PrimaryStewardAllocationStatus.RESOLVED:
                return next_ == PrimaryStewardAllocationStatus.ARCHIVED
            case PrimaryStewardAllocationStatus.REOPENED:
                return next_ == PrimaryStewardAllocationStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryStewardAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary steward allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(float(self.created_at) * float(self.bytes_scanned), 2)

    def copy(self) -> PrimaryStewardAllocation:
        return PrimaryStewardAllocation(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            bytes_scanned=self.bytes_scanned,
            currency=self.currency,
            budget=self.budget,
            approved=self.approved,
            checksum=self.checksum,
            reviewer=self.reviewer,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_steward_allocation(code: str, title: str) -> PrimaryStewardAllocation:
    """Starts a primary steward allocation in status open."""
    return PrimaryStewardAllocation(
        code=code,
        title=title,
        created_at=0,
        bytes_scanned=0,
        currency="",
        budget=0.0,
        approved=False,
        checksum="",
        reviewer="",
        owner_team="",
        status=PrimaryStewardAllocationStatus.OPEN,
    )


class PrimaryStewardAllocationRule(Protocol):
    """A rule a primary steward allocation must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryStewardAllocation) -> list[str]: ...


@dataclass
class PrimaryStewardAllocationCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryStewardAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryStewardAllocationRequiredCurrencyRule:
    message: str

    def check(self, item: PrimaryStewardAllocation) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStewardAllocationRequiredChecksumRule:
    message: str

    def check(self, item: PrimaryStewardAllocation) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStewardAllocationApprovedGuardRule:
    limit: int

    def check(self, item: PrimaryStewardAllocation) -> list[str]:
        if item.approved and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryStewardAllocationAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: PrimaryStewardAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is expired"]
        return []


@dataclass
class PrimaryStewardAllocationCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryStewardAllocation) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryStewardAllocationValidator:
    """Runs every rule of a primary steward allocation."""

    rules: list[PrimaryStewardAllocationRule]

    def validate(self, item: PrimaryStewardAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryStewardAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryStewardAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_steward_allocation_validator() -> PrimaryStewardAllocationValidator:
    return PrimaryStewardAllocationValidator(
        rules=[PrimaryStewardAllocationCodePrefixRule(prefix="X"), PrimaryStewardAllocationRequiredCurrencyRule(message="primary steward allocation needs this field"), PrimaryStewardAllocationRequiredChecksumRule(message="primary steward allocation needs an entry"), PrimaryStewardAllocationApprovedGuardRule(limit=255), PrimaryStewardAllocationAllowedOwnerTeamRule(allowed=["seasonal", "legacy", "default"]), PrimaryStewardAllocationCreatedAtRangeRule(min=32, max=80)],
    )


class PrimaryStewardAllocationStore(Protocol):
    """Keeps primary steward allocations by code."""

    def find(self, code: str) -> PrimaryStewardAllocation | None: ...

    def save(self, item: PrimaryStewardAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryStewardAllocation]: ...


@dataclass
class MemoryPrimaryStewardAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryStewardAllocation]
    order: list[str]

    def find(self, code: str) -> PrimaryStewardAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryStewardAllocation) -> None:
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

    def list(self) -> list[PrimaryStewardAllocation]:
        out: list[PrimaryStewardAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_steward_allocation_store() -> PrimaryStewardAllocationStore:
    return MemoryPrimaryStewardAllocationStore(items={}, order=[])


@dataclass
class CachedPrimaryStewardAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryStewardAllocationStore
    entries: dict[str, PrimaryStewardAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryStewardAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryStewardAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryStewardAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryStewardAllocation]:
        return self.inner.list()


def new_cached_primary_steward_allocation_store(
    inner: MemoryPrimaryStewardAllocationStore,
    ttl: int,
    clock: Clock,
) -> PrimaryStewardAllocationStore:
    return CachedPrimaryStewardAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryStewardAllocationQuery:
    """Selects primary steward allocations. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryStewardAllocation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryStewardAllocation]) -> list[PrimaryStewardAllocation]:
        matched: list[PrimaryStewardAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_steward_allocations(
    store: PrimaryStewardAllocationStore,
    query: PrimaryStewardAllocationQuery,
) -> list[PrimaryStewardAllocation]:
    return query.apply(store.list())


@dataclass
class PrimaryStewardAllocationView:
    """How screens and exports show a primary steward allocation."""

    code: str
    title: str
    created_at_text: str
    bytes_scanned: str
    currency: str
    budget_text: str
    approved_text: str
    checksum: str
    reviewer_text: str
    owner_team: str
    status_label: str


def to_primary_steward_allocation_view(item: PrimaryStewardAllocation) -> PrimaryStewardAllocationView:
    return PrimaryStewardAllocationView(
        code=truncate(item.code, 64),
        title=item.title,
        created_at_text=str(item.created_at),
        bytes_scanned=str(item.bytes_scanned),
        currency=truncate(item.currency, 80),
        budget_text=format(item.budget, ".2f"),
        approved_text=f"{item.approved}",
        checksum=item.checksum,
        reviewer_text=truncate(item.reviewer, 40),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_primary_steward_allocation_views(
    items: list[PrimaryStewardAllocation],
) -> list[PrimaryStewardAllocationView]:
    views: list[PrimaryStewardAllocationView] = []
    for item in items:
        views.append(to_primary_steward_allocation_view(item))
    return views


def sum_primary_steward_allocation_view(view: PrimaryStewardAllocationView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_budget = float(view.budget_text)
    return float(parsed_created_at) + float(parsed_bytes_scanned) + parsed_budget


@dataclass
class PrimaryStewardAllocationDesk:
    """Moves primary steward allocations through their life cycle and keeps a journal of what it did."""

    store: PrimaryStewardAllocationStore
    validator: PrimaryStewardAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary steward allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryStewardAllocationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary steward allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryStewardAllocationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_steward_allocation_desk(
    store: PrimaryStewardAllocationStore,
    clock: Clock,
) -> PrimaryStewardAllocationDesk:
    return PrimaryStewardAllocationDesk(
        store=store,
        validator=default_primary_steward_allocation_validator(),
        clock=clock,
        journal=[],
    )


def primary_steward_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72730.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72730.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_steward_allocation_code(code: str) -> str:
    """Puts a primary steward allocation code in its canonical PSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSA-"):
        return clean
    return f"PSA-{clean.replace(' ', '-')}"


def primary_steward_allocation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_primary_steward_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
