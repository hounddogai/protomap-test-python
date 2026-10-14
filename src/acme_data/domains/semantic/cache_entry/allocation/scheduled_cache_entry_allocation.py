"""Scheduled cache entry allocations: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCacheEntryAllocationStatus(StrEnum):
    """Where a scheduled cache entry allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledCacheEntryAllocation:
    """A scheduled cache entry allocation. Its code is unique within a tenant."""

    code: str
    title: str
    checksum: str
    column: str
    source: str
    maximum: float
    batch_size: int
    attributes: dict[str, str]
    status: ScheduledCacheEntryAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCacheEntryAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCacheEntryAllocationStatus) -> bool:
        match self.status:
            case ScheduledCacheEntryAllocationStatus.PLANNED:
                match next_:
                    case ScheduledCacheEntryAllocationStatus.SCHEDULED | ScheduledCacheEntryAllocationStatus.CANCELLED:
                        return True
                return False
            case ScheduledCacheEntryAllocationStatus.SCHEDULED:
                return next_ == ScheduledCacheEntryAllocationStatus.COMPLETED or next_ == ScheduledCacheEntryAllocationStatus.CANCELLED
            case ScheduledCacheEntryAllocationStatus.IN_PROGRESS:
                return next_ == ScheduledCacheEntryAllocationStatus.COMPLETED
            case ScheduledCacheEntryAllocationStatus.COMPLETED:
                return next_ == ScheduledCacheEntryAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledCacheEntryAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cache entry allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.batch_size) + self.maximum, 2)

    def copy(self) -> ScheduledCacheEntryAllocation:
        return ScheduledCacheEntryAllocation(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            column=self.column,
            source=self.source,
            maximum=self.maximum,
            batch_size=self.batch_size,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_cache_entry_allocation(code: str, title: str) -> ScheduledCacheEntryAllocation:
    """Starts a scheduled cache entry allocation in status planned."""
    return ScheduledCacheEntryAllocation(
        code=code,
        title=title,
        checksum="",
        column="",
        source="",
        maximum=0.0,
        batch_size=0,
        attributes={},
        status=ScheduledCacheEntryAllocationStatus.PLANNED,
    )


class ScheduledCacheEntryAllocationRule(Protocol):
    """A rule a scheduled cache entry allocation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCacheEntryAllocation) -> list[str]: ...


@dataclass
class ScheduledCacheEntryAllocationRequiredCodeRule:
    message: str

    def check(self, item: ScheduledCacheEntryAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCacheEntryAllocationCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCacheEntryAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCacheEntryAllocationRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledCacheEntryAllocation) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCacheEntryAllocationValidator:
    """Runs every rule of a scheduled cache entry allocation."""

    rules: list[ScheduledCacheEntryAllocationRule]

    def validate(self, item: ScheduledCacheEntryAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCacheEntryAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCacheEntryAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cache_entry_allocation_validator() -> ScheduledCacheEntryAllocationValidator:
    return ScheduledCacheEntryAllocationValidator(
        rules=[ScheduledCacheEntryAllocationRequiredCodeRule(message="scheduled cache entry allocation needs a value"), ScheduledCacheEntryAllocationCodeLengthRule(max_length=16), ScheduledCacheEntryAllocationRequiredChecksumRule(message="scheduled cache entry allocation needs a value")],
    )


class ScheduledCacheEntryAllocationStore(Protocol):
    """Keeps scheduled cache entry allocations by code."""

    def find(self, code: str) -> ScheduledCacheEntryAllocation | None: ...

    def save(self, item: ScheduledCacheEntryAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCacheEntryAllocation]: ...


@dataclass
class MemoryScheduledCacheEntryAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCacheEntryAllocation]
    order: list[str]

    def find(self, code: str) -> ScheduledCacheEntryAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCacheEntryAllocation) -> None:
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

    def list(self) -> list[ScheduledCacheEntryAllocation]:
        out: list[ScheduledCacheEntryAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cache_entry_allocation_store() -> ScheduledCacheEntryAllocationStore:
    return MemoryScheduledCacheEntryAllocationStore(items={}, order=[])


@dataclass
class CachedScheduledCacheEntryAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCacheEntryAllocationStore
    entries: dict[str, ScheduledCacheEntryAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCacheEntryAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCacheEntryAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCacheEntryAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCacheEntryAllocation]:
        return self.inner.list()


def new_cached_scheduled_cache_entry_allocation_store(
    inner: MemoryScheduledCacheEntryAllocationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCacheEntryAllocationStore:
    return CachedScheduledCacheEntryAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCacheEntryAllocationQuery:
    """Selects scheduled cache entry allocations. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCacheEntryAllocation) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCacheEntryAllocation]) -> list[ScheduledCacheEntryAllocation]:
        matched: list[ScheduledCacheEntryAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cache_entry_allocations(
    store: ScheduledCacheEntryAllocationStore,
    query: ScheduledCacheEntryAllocationQuery,
) -> list[ScheduledCacheEntryAllocation]:
    return query.apply(store.list())


@dataclass
class ScheduledCacheEntryAllocationReport:
    """Totals of scheduled cache entry allocations by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_scheduled_cache_entry_allocation_report(
    title: str,
    items: list[ScheduledCacheEntryAllocation],
    clock: Clock,
) -> ScheduledCacheEntryAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledCacheEntryAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCacheEntryAllocationWorkflow:
    """Moves scheduled cache entry allocations through their life cycle and keeps a journal of what it did."""

    store: ScheduledCacheEntryAllocationStore
    validator: ScheduledCacheEntryAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cache entry allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCacheEntryAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cache entry allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCacheEntryAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_scheduled_cache_entry_allocation_workflow(
    store: ScheduledCacheEntryAllocationStore,
    clock: Clock,
) -> ScheduledCacheEntryAllocationWorkflow:
    return ScheduledCacheEntryAllocationWorkflow(
        store=store,
        validator=default_scheduled_cache_entry_allocation_validator(),
        clock=clock,
        journal=[],
    )


def merge_scheduled_cache_entry_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_cache_entry_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_cache_entry_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84060.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84060.0:
            break
        spent += amount
        accepted += 1
    return accepted
