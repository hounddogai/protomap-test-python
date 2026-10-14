"""Manual purpose cycles: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ManualPurposeCycleStatus(StrEnum):
    """Where a manual purpose cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualPurposeCycle:
    """One manual purpose cycle, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    contact_email: str
    discount: float
    capacity: int
    row_count: int
    updated_at: int
    status: ManualPurposeCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPurposeCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualPurposeCycleStatus) -> bool:
        match self.status:
            case ManualPurposeCycleStatus.PLANNED:
                return next_ == ManualPurposeCycleStatus.SCHEDULED
            case ManualPurposeCycleStatus.SCHEDULED:
                match next_:
                    case ManualPurposeCycleStatus.IN_PROGRESS | ManualPurposeCycleStatus.CANCELLED:
                        return True
                return False
            case ManualPurposeCycleStatus.IN_PROGRESS:
                return next_ == ManualPurposeCycleStatus.CANCELLED
            case ManualPurposeCycleStatus.COMPLETED:
                return next_ == ManualPurposeCycleStatus.CANCELLED
        return False

    def move_to(self, next_: ManualPurposeCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual purpose cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'manual purpose cycle'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) * float(self.freshness_hours), 2)

    def copy(self) -> ManualPurposeCycle:
        return ManualPurposeCycle(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            contact_email=self.contact_email,
            discount=self.discount,
            capacity=self.capacity,
            row_count=self.row_count,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_purpose_cycle(code: str, title: str) -> ManualPurposeCycle:
    """Starts a manual purpose cycle in status planned."""
    return ManualPurposeCycle(
        code=code,
        title=title,
        freshness_hours=0,
        contact_email="",
        discount=0.0,
        capacity=0,
        row_count=0,
        updated_at=0,
        status=ManualPurposeCycleStatus.PLANNED,
    )


class ManualPurposeCycleStore(Protocol):
    """Keeps manual purpose cycles by code."""

    def find(self, code: str) -> ManualPurposeCycle | None: ...

    def save(self, item: ManualPurposeCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPurposeCycle]: ...


@dataclass
class MemoryManualPurposeCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPurposeCycle]
    order: list[str]

    def find(self, code: str) -> ManualPurposeCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPurposeCycle) -> None:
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

    def list(self) -> list[ManualPurposeCycle]:
        out: list[ManualPurposeCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_purpose_cycle_store() -> ManualPurposeCycleStore:
    return MemoryManualPurposeCycleStore(items={}, order=[])


@dataclass
class CachedManualPurposeCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPurposeCycleStore
    entries: dict[str, ManualPurposeCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPurposeCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPurposeCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPurposeCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPurposeCycle]:
        return self.inner.list()


def new_cached_manual_purpose_cycle_store(
    inner: MemoryManualPurposeCycleStore,
    ttl: int,
    clock: Clock,
) -> ManualPurposeCycleStore:
    return CachedManualPurposeCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualPurposeCycleQuery:
    """Selects manual purpose cycles. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPurposeCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPurposeCycle]) -> list[ManualPurposeCycle]:
        matched: list[ManualPurposeCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_purpose_cycles(
    store: ManualPurposeCycleStore,
    query: ManualPurposeCycleQuery,
) -> list[ManualPurposeCycle]:
    return query.apply(store.list())


@dataclass
class ManualPurposeCycleView:
    """How screens and exports show a manual purpose cycle."""

    code_text: str
    title: str
    freshness_hours: str
    contact_email: str
    discount: str
    capacity: str
    row_count_text: str
    updated_at: str
    status_label: str


def to_manual_purpose_cycle_view(item: ManualPurposeCycle) -> ManualPurposeCycleView:
    return ManualPurposeCycleView(
        code_text=item.code,
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        contact_email=item.contact_email,
        discount=format(item.discount, ".2f"),
        capacity=str(item.capacity),
        row_count_text=str(item.row_count),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_purpose_cycle_views(items: list[ManualPurposeCycle]) -> list[ManualPurposeCycleView]:
    views: list[ManualPurposeCycleView] = []
    for item in items:
        views.append(to_manual_purpose_cycle_view(item))
    return views


def sum_manual_purpose_cycle_view(view: ManualPurposeCycleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_discount = float(view.discount)
    parsed_capacity = int(view.capacity)
    return float(parsed_freshness_hours) + parsed_discount + float(parsed_capacity)


def manual_purpose_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_manual_purpose_cycle(score: float) -> str:
    """Names the band a manual purpose cycle score falls in."""
    if score < 17.6:
        return "critical"
    if score < 32.9:
        return "medium"
    return "high"
