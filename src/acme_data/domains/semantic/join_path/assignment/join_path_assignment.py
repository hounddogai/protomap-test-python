"""Join path assignments: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathAssignmentStatus(StrEnum):
    """Where a join path assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class JoinPathAssignment:
    """A join path assignment. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    weight: float
    feature_name: str
    status: JoinPathAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: JoinPathAssignmentStatus) -> bool:
        match self.status:
            case JoinPathAssignmentStatus.DRAFT:
                match next_:
                    case JoinPathAssignmentStatus.PENDING | JoinPathAssignmentStatus.ACTIVE:
                        return True
                return False
            case JoinPathAssignmentStatus.PENDING:
                return next_ == JoinPathAssignmentStatus.ACTIVE or next_ == JoinPathAssignmentStatus.CLOSED
            case JoinPathAssignmentStatus.ACTIVE:
                match next_:
                    case JoinPathAssignmentStatus.CLOSED:
                        return True
                return False
            case JoinPathAssignmentStatus.SUSPENDED:
                return next_ == JoinPathAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: JoinPathAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> JoinPathAssignment:
        return JoinPathAssignment(
            code=self.code,
            label=self.label,
            visible=self.visible,
            weight=self.weight,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_join_path_assignment(code: str, label: str) -> JoinPathAssignment:
    """Starts a join path assignment in status draft."""
    return JoinPathAssignment(
        code=code,
        label=label,
        visible=False,
        weight=0.0,
        feature_name="",
        status=JoinPathAssignmentStatus.DRAFT,
    )


class JoinPathAssignmentStore(Protocol):
    """Keeps join path assignments by code."""

    def find(self, code: str) -> JoinPathAssignment | None: ...

    def save(self, item: JoinPathAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathAssignment]: ...


@dataclass
class MemoryJoinPathAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathAssignment]
    order: list[str]

    def find(self, code: str) -> JoinPathAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathAssignment) -> None:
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

    def list(self) -> list[JoinPathAssignment]:
        out: list[JoinPathAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_assignment_store() -> JoinPathAssignmentStore:
    return MemoryJoinPathAssignmentStore(items={}, order=[])


@dataclass
class CachedJoinPathAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathAssignmentStore
    entries: dict[str, JoinPathAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathAssignment]:
        return self.inner.list()


def new_cached_join_path_assignment_store(
    inner: MemoryJoinPathAssignmentStore,
    ttl: int,
    clock: Clock,
) -> JoinPathAssignmentStore:
    return CachedJoinPathAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class JoinPathAssignmentQuery:
    """Selects join path assignments. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathAssignment]) -> list[JoinPathAssignment]:
        matched: list[JoinPathAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_assignments(
    store: JoinPathAssignmentStore,
    query: JoinPathAssignmentQuery,
) -> list[JoinPathAssignment]:
    return query.apply(store.list())


@dataclass
class JoinPathAssignmentReport:
    """Totals of join path assignments by label."""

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


def build_join_path_assignment_report(
    title: str,
    items: list[JoinPathAssignment],
    clock: Clock,
) -> JoinPathAssignmentReport:
    groups: dict[str, list[JoinPathAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[JoinPathAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return JoinPathAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def join_path_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def join_path_assignment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def join_path_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71706.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71706.0:
            break
        spent += amount
        accepted += 1
    return accepted
