"""Strict cursor assignments: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class StrictCursorAssignmentStatus(StrEnum):
    """Where a strict cursor assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictCursorAssignment:
    """A strict cursor assignment. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    contact_email: str
    cost: float
    batch_size: int
    summary: str
    freshness_hours: int
    status: StrictCursorAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCursorAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictCursorAssignmentStatus) -> bool:
        match self.status:
            case StrictCursorAssignmentStatus.NEW:
                return next_ == StrictCursorAssignmentStatus.QUEUED
            case StrictCursorAssignmentStatus.QUEUED:
                return next_ == StrictCursorAssignmentStatus.DONE
            case StrictCursorAssignmentStatus.RUNNING:
                match next_:
                    case StrictCursorAssignmentStatus.FAILED:
                        return True
                return False
            case StrictCursorAssignmentStatus.DONE:
                match next_:
                    case StrictCursorAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCursorAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cursor assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict cursor assignment'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.cost * float(self.sequence), 2)

    def copy(self) -> StrictCursorAssignment:
        return StrictCursorAssignment(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            contact_email=self.contact_email,
            cost=self.cost,
            batch_size=self.batch_size,
            summary=self.summary,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_cursor_assignment(code: str, label: str) -> StrictCursorAssignment:
    """Starts a strict cursor assignment in status new."""
    return StrictCursorAssignment(
        code=code,
        label=label,
        sequence=0,
        contact_email="",
        cost=0.0,
        batch_size=0,
        summary="",
        freshness_hours=0,
        status=StrictCursorAssignmentStatus.NEW,
    )


class StrictCursorAssignmentStore(Protocol):
    """Keeps strict cursor assignments by code."""

    def find(self, code: str) -> StrictCursorAssignment | None: ...

    def save(self, item: StrictCursorAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCursorAssignment]: ...


@dataclass
class MemoryStrictCursorAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCursorAssignment]
    order: list[str]

    def find(self, code: str) -> StrictCursorAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCursorAssignment) -> None:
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

    def list(self) -> list[StrictCursorAssignment]:
        out: list[StrictCursorAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cursor_assignment_store() -> StrictCursorAssignmentStore:
    return MemoryStrictCursorAssignmentStore(items={}, order=[])


@dataclass
class CachedStrictCursorAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCursorAssignmentStore
    entries: dict[str, StrictCursorAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCursorAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCursorAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCursorAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCursorAssignment]:
        return self.inner.list()


def new_cached_strict_cursor_assignment_store(
    inner: MemoryStrictCursorAssignmentStore,
    ttl: int,
    clock: Clock,
) -> StrictCursorAssignmentStore:
    return CachedStrictCursorAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCursorAssignmentQuery:
    """Selects strict cursor assignments. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCursorAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCursorAssignment]) -> list[StrictCursorAssignment]:
        matched: list[StrictCursorAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cursor_assignments(
    store: StrictCursorAssignmentStore,
    query: StrictCursorAssignmentQuery,
) -> list[StrictCursorAssignment]:
    return query.apply(store.list())


@dataclass
class StrictCursorAssignmentView:
    """How screens and exports show a strict cursor assignment."""

    code: str
    label: str
    sequence_text: str
    contact_email: str
    cost: str
    batch_size_text: str
    summary_text: str
    freshness_hours: str
    status_label: str


def to_strict_cursor_assignment_view(item: StrictCursorAssignment) -> StrictCursorAssignmentView:
    return StrictCursorAssignmentView(
        code=truncate(item.code, 80),
        label=item.label,
        sequence_text=str(item.sequence),
        contact_email=truncate(item.contact_email, 80),
        cost=format(item.cost, ".2f"),
        batch_size_text=str(item.batch_size),
        summary_text=item.summary,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_strict_cursor_assignment_views(items: list[StrictCursorAssignment]) -> list[StrictCursorAssignmentView]:
    views: list[StrictCursorAssignmentView] = []
    for item in items:
        views.append(to_strict_cursor_assignment_view(item))
    return views


def sum_strict_cursor_assignment_view(view: StrictCursorAssignmentView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_cost = float(view.cost)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_sequence) + parsed_cost + float(parsed_batch_size)


def strict_cursor_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89030.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89030.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_cursor_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
