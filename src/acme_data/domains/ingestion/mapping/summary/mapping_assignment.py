"""Mapping assignments: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.snapshot.throttle_snapshot import classify_throttle_snapshot
from acme_data.domains.ingestion.throttle.snapshot.throttle_variance import ThrottleVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class MappingAssignmentStatus(StrEnum):
    """Where a mapping assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingAssignment:
    """A mapping assignment as the mapping team keeps it."""

    code: str
    title: str
    attempts: int
    discount: float
    ceiling: float
    status: MappingAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingAssignmentStatus) -> bool:
        match self.status:
            case MappingAssignmentStatus.PROPOSED:
                return next_ == MappingAssignmentStatus.APPROVED or next_ == MappingAssignmentStatus.REJECTED
            case MappingAssignmentStatus.APPROVED:
                return next_ == MappingAssignmentStatus.REJECTED
            case MappingAssignmentStatus.REJECTED:
                match next_:
                    case MappingAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MappingAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.discount * float(self.attempts), 2)

    def copy(self) -> MappingAssignment:
        return MappingAssignment(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            discount=self.discount,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_mapping_assignment(code: str, title: str) -> MappingAssignment:
    """Starts a mapping assignment in status proposed."""
    return MappingAssignment(
        code=code,
        title=title,
        attempts=0,
        discount=0.0,
        ceiling=0.0,
        status=MappingAssignmentStatus.PROPOSED,
    )


class MappingAssignmentStore(Protocol):
    """Keeps mapping assignments by code."""

    def find(self, code: str) -> MappingAssignment | None: ...

    def save(self, item: MappingAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingAssignment]: ...


@dataclass
class MemoryMappingAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingAssignment]
    order: list[str]

    def find(self, code: str) -> MappingAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingAssignment) -> None:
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

    def list(self) -> list[MappingAssignment]:
        out: list[MappingAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_assignment_store() -> MappingAssignmentStore:
    return MemoryMappingAssignmentStore(items={}, order=[])


@dataclass
class CachedMappingAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingAssignmentStore
    entries: dict[str, MappingAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingAssignment]:
        return self.inner.list()


def new_cached_mapping_assignment_store(
    inner: MemoryMappingAssignmentStore,
    ttl: int,
    clock: Clock,
) -> MappingAssignmentStore:
    return CachedMappingAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingAssignmentQuery:
    """Selects mapping assignments. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingAssignment]) -> list[MappingAssignment]:
        matched: list[MappingAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_assignments(
    store: MappingAssignmentStore,
    query: MappingAssignmentQuery,
) -> list[MappingAssignment]:
    return query.apply(store.list())


def mapping_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90407.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90407.0:
            break
        spent += amount
        accepted += 1
    return accepted


def mapping_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def mapping_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_mapping_assignment_code(code: str) -> str:
    """Puts a mapping assignment code in its canonical MA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MA-"):
        return clean
    return f"MA-{clean.replace(' ', '-')}"


def summarize_throttle_variances_for_assignment(items: list[ThrottleVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_mapping_assignments_from_variance(items: list[ThrottleVariance]) -> list[MappingAssignment]:
    out: list[MappingAssignment] = []
    for item in items:
        derived = new_mapping_assignment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_mapping_assignment(item: MappingAssignment) -> str:
    return classify_throttle_snapshot(item.effective_total())
