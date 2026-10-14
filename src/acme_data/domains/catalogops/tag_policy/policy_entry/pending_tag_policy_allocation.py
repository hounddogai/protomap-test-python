"""Pending tag policy allocations: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingTagPolicyAllocationStatus(StrEnum):
    """Where a pending tag policy allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingTagPolicyAllocation:
    """One pending tag policy allocation, with what the planners need to act on it."""

    code: str
    name: str
    rate: float
    maximum: float
    weight: float
    currency: str
    priority: int
    contact_email: str
    checksum: str
    starts_at: int
    status: PendingTagPolicyAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTagPolicyAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingTagPolicyAllocationStatus) -> bool:
        match self.status:
            case PendingTagPolicyAllocationStatus.DRAFT:
                return next_ == PendingTagPolicyAllocationStatus.ACTIVE
            case PendingTagPolicyAllocationStatus.PENDING:
                match next_:
                    case PendingTagPolicyAllocationStatus.SUSPENDED:
                        return True
                return False
            case PendingTagPolicyAllocationStatus.ACTIVE:
                match next_:
                    case PendingTagPolicyAllocationStatus.SUSPENDED:
                        return True
                return False
            case PendingTagPolicyAllocationStatus.SUSPENDED:
                return next_ == PendingTagPolicyAllocationStatus.CLOSED
        return False

    def move_to(self, next_: PendingTagPolicyAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending tag policy allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(self.maximum - self.weight, 2)

    def copy(self) -> PendingTagPolicyAllocation:
        return PendingTagPolicyAllocation(
            code=self.code,
            name=self.name,
            rate=self.rate,
            maximum=self.maximum,
            weight=self.weight,
            currency=self.currency,
            priority=self.priority,
            contact_email=self.contact_email,
            checksum=self.checksum,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_tag_policy_allocation(code: str, name: str) -> PendingTagPolicyAllocation:
    """Starts a pending tag policy allocation in status draft."""
    return PendingTagPolicyAllocation(
        code=code,
        name=name,
        rate=0.0,
        maximum=0.0,
        weight=0.0,
        currency="",
        priority=0,
        contact_email="",
        checksum="",
        starts_at=0,
        status=PendingTagPolicyAllocationStatus.DRAFT,
    )


class PendingTagPolicyAllocationRule(Protocol):
    """A rule a pending tag policy allocation must pass. Check returns its problems, or none."""

    def check(self, item: PendingTagPolicyAllocation) -> list[str]: ...


@dataclass
class PendingTagPolicyAllocationCodePrefixRule:
    prefix: str

    def check(self, item: PendingTagPolicyAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingTagPolicyAllocationCurrencyLengthRule:
    max_length: int

    def check(self, item: PendingTagPolicyAllocation) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTagPolicyAllocationWeightRangeRule:
    min: float
    max: float

    def check(self, item: PendingTagPolicyAllocation) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingTagPolicyAllocationRequiredContactEmailRule:
    message: str

    def check(self, item: PendingTagPolicyAllocation) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTagPolicyAllocationContactEmailLengthRule:
    max_length: int

    def check(self, item: PendingTagPolicyAllocation) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTagPolicyAllocationValidator:
    """Runs every rule of a pending tag policy allocation."""

    rules: list[PendingTagPolicyAllocationRule]

    def validate(self, item: PendingTagPolicyAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingTagPolicyAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTagPolicyAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_tag_policy_allocation_validator() -> PendingTagPolicyAllocationValidator:
    return PendingTagPolicyAllocationValidator(
        rules=[PendingTagPolicyAllocationCodePrefixRule(prefix="Q"), PendingTagPolicyAllocationCurrencyLengthRule(max_length=3600), PendingTagPolicyAllocationWeightRangeRule(min=8.5, max=655.4), PendingTagPolicyAllocationRequiredContactEmailRule(message="pending tag policy allocation needs an entry"), PendingTagPolicyAllocationContactEmailLengthRule(max_length=86400)],
    )


class PendingTagPolicyAllocationStore(Protocol):
    """Keeps pending tag policy allocations by code."""

    def find(self, code: str) -> PendingTagPolicyAllocation | None: ...

    def save(self, item: PendingTagPolicyAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTagPolicyAllocation]: ...


@dataclass
class MemoryPendingTagPolicyAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTagPolicyAllocation]
    order: list[str]

    def find(self, code: str) -> PendingTagPolicyAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTagPolicyAllocation) -> None:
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

    def list(self) -> list[PendingTagPolicyAllocation]:
        out: list[PendingTagPolicyAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_tag_policy_allocation_store() -> PendingTagPolicyAllocationStore:
    return MemoryPendingTagPolicyAllocationStore(items={}, order=[])


@dataclass
class CachedPendingTagPolicyAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTagPolicyAllocationStore
    entries: dict[str, PendingTagPolicyAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTagPolicyAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTagPolicyAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTagPolicyAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTagPolicyAllocation]:
        return self.inner.list()


def new_cached_pending_tag_policy_allocation_store(
    inner: MemoryPendingTagPolicyAllocationStore,
    ttl: int,
    clock: Clock,
) -> PendingTagPolicyAllocationStore:
    return CachedPendingTagPolicyAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingTagPolicyAllocationQuery:
    """Selects pending tag policy allocations. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTagPolicyAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTagPolicyAllocation]) -> list[PendingTagPolicyAllocation]:
        matched: list[PendingTagPolicyAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_tag_policy_allocations(
    store: PendingTagPolicyAllocationStore,
    query: PendingTagPolicyAllocationQuery,
) -> list[PendingTagPolicyAllocation]:
    return query.apply(store.list())


@dataclass
class PendingTagPolicyAllocationReport:
    """Totals of pending tag policy allocations by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_pending_tag_policy_allocation_report(
    title: str,
    items: list[PendingTagPolicyAllocation],
    clock: Clock,
) -> PendingTagPolicyAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PendingTagPolicyAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_tag_policy_allocation_code(code: str) -> str:
    """Puts a pending tag policy allocation code in its canonical PTPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PTPA-"):
        return clean
    return f"PTPA-{clean.replace(' ', '-')}"


def pending_tag_policy_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
