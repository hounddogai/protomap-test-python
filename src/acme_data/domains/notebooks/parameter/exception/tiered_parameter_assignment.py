"""Tiered parameter assignments: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredParameterAssignmentStatus(StrEnum):
    """Where a tiered parameter assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredParameterAssignment:
    """A tiered parameter assignment as the parameter team keeps it."""

    code: str
    name: str
    category: str
    accuracy: float
    currency: str
    grace_days: int
    status: TieredParameterAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredParameterAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredParameterAssignmentStatus) -> bool:
        match self.status:
            case TieredParameterAssignmentStatus.PROPOSED:
                return next_ == TieredParameterAssignmentStatus.APPROVED or next_ == TieredParameterAssignmentStatus.WITHDRAWN
            case TieredParameterAssignmentStatus.APPROVED:
                return next_ == TieredParameterAssignmentStatus.REJECTED or next_ == TieredParameterAssignmentStatus.WITHDRAWN
            case TieredParameterAssignmentStatus.REJECTED:
                return next_ == TieredParameterAssignmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredParameterAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered parameter assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered parameter assignment'} {self.code}"

    def projected_value(self) -> float:
        return round(self.accuracy * float(self.grace_days), 2)

    def copy(self) -> TieredParameterAssignment:
        return TieredParameterAssignment(
            code=self.code,
            name=self.name,
            category=self.category,
            accuracy=self.accuracy,
            currency=self.currency,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_parameter_assignment(code: str, name: str) -> TieredParameterAssignment:
    """Starts a tiered parameter assignment in status proposed."""
    return TieredParameterAssignment(
        code=code,
        name=name,
        category="",
        accuracy=0.0,
        currency="",
        grace_days=0,
        status=TieredParameterAssignmentStatus.PROPOSED,
    )


class TieredParameterAssignmentStore(Protocol):
    """Keeps tiered parameter assignments by code."""

    def find(self, code: str) -> TieredParameterAssignment | None: ...

    def save(self, item: TieredParameterAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredParameterAssignment]: ...


@dataclass
class MemoryTieredParameterAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredParameterAssignment]
    order: list[str]

    def find(self, code: str) -> TieredParameterAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredParameterAssignment) -> None:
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

    def list(self) -> list[TieredParameterAssignment]:
        out: list[TieredParameterAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_parameter_assignment_store() -> TieredParameterAssignmentStore:
    return MemoryTieredParameterAssignmentStore(items={}, order=[])


@dataclass
class CachedTieredParameterAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredParameterAssignmentStore
    entries: dict[str, TieredParameterAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredParameterAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredParameterAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredParameterAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredParameterAssignment]:
        return self.inner.list()


def new_cached_tiered_parameter_assignment_store(
    inner: MemoryTieredParameterAssignmentStore,
    ttl: int,
    clock: Clock,
) -> TieredParameterAssignmentStore:
    return CachedTieredParameterAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredParameterAssignmentQuery:
    """Selects tiered parameter assignments. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredParameterAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredParameterAssignment]) -> list[TieredParameterAssignment]:
        matched: list[TieredParameterAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_parameter_assignments(
    store: TieredParameterAssignmentStore,
    query: TieredParameterAssignmentQuery,
) -> list[TieredParameterAssignment]:
    return query.apply(store.list())


@dataclass
class TieredParameterAssignmentView:
    """How screens and exports show a tiered parameter assignment."""

    code: str
    name: str
    category: str
    accuracy: str
    currency: str
    grace_days_text: str
    status_label: str


def to_tiered_parameter_assignment_view(item: TieredParameterAssignment) -> TieredParameterAssignmentView:
    return TieredParameterAssignmentView(
        code=item.code,
        name=item.name,
        category=item.category,
        accuracy=format(item.accuracy, ".2f"),
        currency=item.currency,
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_parameter_assignment_views(
    items: list[TieredParameterAssignment],
) -> list[TieredParameterAssignmentView]:
    views: list[TieredParameterAssignmentView] = []
    for item in items:
        views.append(to_tiered_parameter_assignment_view(item))
    return views


def sum_tiered_parameter_assignment_view(view: TieredParameterAssignmentView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_accuracy + float(parsed_grace_days)


def probe_tiered_parameter_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-parameter-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tiered_parameter_assignment_code(code: str) -> str:
    """Puts a tiered parameter assignment code in its canonical TPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPA-"):
        return clean
    return f"TPA-{clean.replace(' ', '-')}"
