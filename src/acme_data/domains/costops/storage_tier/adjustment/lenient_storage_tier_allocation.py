"""Lenient storage tier allocations: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientStorageTierAllocationStatus(StrEnum):
    """Where a lenient storage tier allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientStorageTierAllocation:
    """The record of a lenient storage tier allocation and its current status."""

    code: str
    label: str
    row_count: int
    margin: float
    window_days: int
    description: str
    status: LenientStorageTierAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientStorageTierAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientStorageTierAllocationStatus) -> bool:
        match self.status:
            case LenientStorageTierAllocationStatus.DRAFT:
                return next_ == LenientStorageTierAllocationStatus.PENDING
            case LenientStorageTierAllocationStatus.PENDING:
                return next_ == LenientStorageTierAllocationStatus.CLOSED
            case LenientStorageTierAllocationStatus.ACTIVE:
                return next_ == LenientStorageTierAllocationStatus.SUSPENDED or next_ == LenientStorageTierAllocationStatus.CLOSED
            case LenientStorageTierAllocationStatus.SUSPENDED:
                match next_:
                    case LenientStorageTierAllocationStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientStorageTierAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient storage tier allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.row_count) * float(self.window_days), 2)

    def copy(self) -> LenientStorageTierAllocation:
        return LenientStorageTierAllocation(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            margin=self.margin,
            window_days=self.window_days,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_storage_tier_allocation(code: str, label: str) -> LenientStorageTierAllocation:
    """Starts a lenient storage tier allocation in status draft."""
    return LenientStorageTierAllocation(
        code=code,
        label=label,
        row_count=0,
        margin=0.0,
        window_days=0,
        description="",
        status=LenientStorageTierAllocationStatus.DRAFT,
    )


class LenientStorageTierAllocationStore(Protocol):
    """Keeps lenient storage tier allocations by code."""

    def find(self, code: str) -> LenientStorageTierAllocation | None: ...

    def save(self, item: LenientStorageTierAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientStorageTierAllocation]: ...


@dataclass
class MemoryLenientStorageTierAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientStorageTierAllocation]
    order: list[str]

    def find(self, code: str) -> LenientStorageTierAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientStorageTierAllocation) -> None:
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

    def list(self) -> list[LenientStorageTierAllocation]:
        out: list[LenientStorageTierAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_storage_tier_allocation_store() -> LenientStorageTierAllocationStore:
    return MemoryLenientStorageTierAllocationStore(items={}, order=[])


@dataclass
class CachedLenientStorageTierAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientStorageTierAllocationStore
    entries: dict[str, LenientStorageTierAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientStorageTierAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientStorageTierAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientStorageTierAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientStorageTierAllocation]:
        return self.inner.list()


def new_cached_lenient_storage_tier_allocation_store(
    inner: MemoryLenientStorageTierAllocationStore,
    ttl: int,
    clock: Clock,
) -> LenientStorageTierAllocationStore:
    return CachedLenientStorageTierAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientStorageTierAllocationQuery:
    """Selects lenient storage tier allocations. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientStorageTierAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientStorageTierAllocation]) -> list[LenientStorageTierAllocation]:
        matched: list[LenientStorageTierAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_storage_tier_allocations(
    store: LenientStorageTierAllocationStore,
    query: LenientStorageTierAllocationQuery,
) -> list[LenientStorageTierAllocation]:
    return query.apply(store.list())


@dataclass
class LenientStorageTierAllocationReport:
    """Totals of lenient storage tier allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_storage_tier_allocation_report(
    title: str,
    items: list[LenientStorageTierAllocation],
    clock: Clock,
) -> LenientStorageTierAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientStorageTierAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_storage_tier_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_lenient_storage_tier_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
