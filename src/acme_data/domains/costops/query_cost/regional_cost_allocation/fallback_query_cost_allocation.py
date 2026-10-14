"""Fallback query cost allocations: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.cost_allocation.capped_query_cost_allocation import (
    CappedQueryCostAllocation,
)
from acme_data.domains.costops.query_cost.cost_allocation.lenient_query_cost_window import (
    lenient_query_cost_window_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackQueryCostAllocationStatus(StrEnum):
    """Where a fallback query cost allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackQueryCostAllocation:
    """A fallback query cost allocation. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    duration_minutes: int
    accuracy: float
    unit: str
    status: FallbackQueryCostAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackQueryCostAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackQueryCostAllocationStatus) -> bool:
        match self.status:
            case FallbackQueryCostAllocationStatus.DRAFT:
                return next_ == FallbackQueryCostAllocationStatus.PENDING or next_ == FallbackQueryCostAllocationStatus.CLOSED
            case FallbackQueryCostAllocationStatus.PENDING:
                return next_ == FallbackQueryCostAllocationStatus.SUSPENDED or next_ == FallbackQueryCostAllocationStatus.CLOSED
            case FallbackQueryCostAllocationStatus.ACTIVE:
                match next_:
                    case FallbackQueryCostAllocationStatus.CLOSED:
                        return True
                return False
            case FallbackQueryCostAllocationStatus.SUSPENDED:
                match next_:
                    case FallbackQueryCostAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackQueryCostAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback query cost allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback query cost allocation'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.quantity) - self.accuracy, 2)

    def copy(self) -> FallbackQueryCostAllocation:
        return FallbackQueryCostAllocation(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_query_cost_allocation(code: str, title: str) -> FallbackQueryCostAllocation:
    """Starts a fallback query cost allocation in status draft."""
    return FallbackQueryCostAllocation(
        code=code,
        title=title,
        quantity=0,
        duration_minutes=0,
        accuracy=0.0,
        unit="",
        status=FallbackQueryCostAllocationStatus.DRAFT,
    )


class FallbackQueryCostAllocationRule(Protocol):
    """A rule a fallback query cost allocation must pass. Check returns its problems, or none."""

    def check(self, item: FallbackQueryCostAllocation) -> list[str]: ...


@dataclass
class FallbackQueryCostAllocationUnitLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostAllocation) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostAllocationCodePrefixRule:
    prefix: str

    def check(self, item: FallbackQueryCostAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackQueryCostAllocationDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackQueryCostAllocation) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackQueryCostAllocationTitleLengthRule:
    max_length: int

    def check(self, item: FallbackQueryCostAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackQueryCostAllocationValidator:
    """Runs every rule of a fallback query cost allocation."""

    rules: list[FallbackQueryCostAllocationRule]

    def validate(self, item: FallbackQueryCostAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackQueryCostAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackQueryCostAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_query_cost_allocation_validator() -> FallbackQueryCostAllocationValidator:
    return FallbackQueryCostAllocationValidator(
        rules=[FallbackQueryCostAllocationUnitLengthRule(max_length=32), FallbackQueryCostAllocationCodePrefixRule(prefix="OPS"), FallbackQueryCostAllocationDurationMinutesRangeRule(min=64, max=86400), FallbackQueryCostAllocationTitleLengthRule(max_length=120)],
    )


class FallbackQueryCostAllocationStore(Protocol):
    """Keeps fallback query cost allocations by code."""

    def find(self, code: str) -> FallbackQueryCostAllocation | None: ...

    def save(self, item: FallbackQueryCostAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackQueryCostAllocation]: ...


@dataclass
class MemoryFallbackQueryCostAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackQueryCostAllocation]
    order: list[str]

    def find(self, code: str) -> FallbackQueryCostAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackQueryCostAllocation) -> None:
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

    def list(self) -> list[FallbackQueryCostAllocation]:
        out: list[FallbackQueryCostAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_query_cost_allocation_store() -> FallbackQueryCostAllocationStore:
    return MemoryFallbackQueryCostAllocationStore(items={}, order=[])


@dataclass
class CachedFallbackQueryCostAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackQueryCostAllocationStore
    entries: dict[str, FallbackQueryCostAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackQueryCostAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackQueryCostAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackQueryCostAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackQueryCostAllocation]:
        return self.inner.list()


def new_cached_fallback_query_cost_allocation_store(
    inner: MemoryFallbackQueryCostAllocationStore,
    ttl: int,
    clock: Clock,
) -> FallbackQueryCostAllocationStore:
    return CachedFallbackQueryCostAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackQueryCostAllocationQuery:
    """Selects fallback query cost allocations. Empty fields match all."""

    unit: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackQueryCostAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackQueryCostAllocation]) -> list[FallbackQueryCostAllocation]:
        matched: list[FallbackQueryCostAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_query_cost_allocations(
    store: FallbackQueryCostAllocationStore,
    query: FallbackQueryCostAllocationQuery,
) -> list[FallbackQueryCostAllocation]:
    return query.apply(store.list())


@dataclass
class FallbackQueryCostAllocationReport:
    """Totals of fallback query cost allocations by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_fallback_query_cost_allocation_report(
    title: str,
    items: list[FallbackQueryCostAllocation],
    clock: Clock,
) -> FallbackQueryCostAllocationReport:
    groups: dict[str, list[FallbackQueryCostAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackQueryCostAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return FallbackQueryCostAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackQueryCostAllocationManager:
    """Moves fallback query cost allocations through their life cycle and keeps a journal of what it did."""

    store: FallbackQueryCostAllocationStore
    validator: FallbackQueryCostAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackQueryCostAllocationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback query cost allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackQueryCostAllocationStatus.CLOSED)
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


def new_fallback_query_cost_allocation_manager(
    store: FallbackQueryCostAllocationStore,
    clock: Clock,
) -> FallbackQueryCostAllocationManager:
    return FallbackQueryCostAllocationManager(
        store=store,
        validator=default_fallback_query_cost_allocation_validator(),
        clock=clock,
        journal=[],
    )


def fallback_query_cost_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def fallback_query_cost_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_capped_query_cost_allocations_for_allocation(
    items: list[CappedQueryCostAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_fallback_query_cost_allocations_from_allocation(
    items: list[CappedQueryCostAllocation],
) -> list[FallbackQueryCostAllocation]:
    out: list[FallbackQueryCostAllocation] = []
    for item in items:
        derived = new_fallback_query_cost_allocation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_fallback_query_cost_allocation(item: FallbackQueryCostAllocation) -> str:
    return lenient_query_cost_window_bucket(item.weighted_total())
