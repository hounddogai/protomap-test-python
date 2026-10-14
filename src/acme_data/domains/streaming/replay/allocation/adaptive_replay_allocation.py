"""Adaptive replay allocations: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class AdaptiveReplayAllocationStatus(StrEnum):
    """Where a adaptive replay allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveReplayAllocation:
    """A adaptive replay allocation as the replay team keeps it."""

    code: str
    title: str
    margin: float
    dataset_id: str
    priority: int
    contact_email: str
    minimum: float
    country: str
    status: AdaptiveReplayAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveReplayAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveReplayAllocationStatus) -> bool:
        match self.status:
            case AdaptiveReplayAllocationStatus.CREATED:
                match next_:
                    case AdaptiveReplayAllocationStatus.PUBLISHED | AdaptiveReplayAllocationStatus.RETIRED:
                        return True
                return False
            case AdaptiveReplayAllocationStatus.VALIDATED:
                return next_ == AdaptiveReplayAllocationStatus.PUBLISHED
            case AdaptiveReplayAllocationStatus.PUBLISHED:
                match next_:
                    case AdaptiveReplayAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveReplayAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive replay allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(self.minimum - float(self.priority), 2)

    def copy(self) -> AdaptiveReplayAllocation:
        return AdaptiveReplayAllocation(
            code=self.code,
            title=self.title,
            margin=self.margin,
            dataset_id=self.dataset_id,
            priority=self.priority,
            contact_email=self.contact_email,
            minimum=self.minimum,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_replay_allocation(code: str, title: str) -> AdaptiveReplayAllocation:
    """Starts a adaptive replay allocation in status created."""
    return AdaptiveReplayAllocation(
        code=code,
        title=title,
        margin=0.0,
        dataset_id="",
        priority=0,
        contact_email="",
        minimum=0.0,
        country="",
        status=AdaptiveReplayAllocationStatus.CREATED,
    )


class AdaptiveReplayAllocationStore(Protocol):
    """Keeps adaptive replay allocations by code."""

    def find(self, code: str) -> AdaptiveReplayAllocation | None: ...

    def save(self, item: AdaptiveReplayAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveReplayAllocation]: ...


@dataclass
class MemoryAdaptiveReplayAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveReplayAllocation]
    order: list[str]

    def find(self, code: str) -> AdaptiveReplayAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveReplayAllocation) -> None:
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

    def list(self) -> list[AdaptiveReplayAllocation]:
        out: list[AdaptiveReplayAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_replay_allocation_store() -> AdaptiveReplayAllocationStore:
    return MemoryAdaptiveReplayAllocationStore(items={}, order=[])


@dataclass
class CachedAdaptiveReplayAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveReplayAllocationStore
    entries: dict[str, AdaptiveReplayAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveReplayAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveReplayAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveReplayAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveReplayAllocation]:
        return self.inner.list()


def new_cached_adaptive_replay_allocation_store(
    inner: MemoryAdaptiveReplayAllocationStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveReplayAllocationStore:
    return CachedAdaptiveReplayAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveReplayAllocationQuery:
    """Selects adaptive replay allocations. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveReplayAllocation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveReplayAllocation]) -> list[AdaptiveReplayAllocation]:
        matched: list[AdaptiveReplayAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_replay_allocations(
    store: AdaptiveReplayAllocationStore,
    query: AdaptiveReplayAllocationQuery,
) -> list[AdaptiveReplayAllocation]:
    return query.apply(store.list())


@dataclass
class AdaptiveReplayAllocationView:
    """How screens and exports show a adaptive replay allocation."""

    code_text: str
    title: str
    margin: str
    dataset_id: str
    priority: str
    contact_email: str
    minimum: str
    country_text: str
    status_label: str


def to_adaptive_replay_allocation_view(item: AdaptiveReplayAllocation) -> AdaptiveReplayAllocationView:
    return AdaptiveReplayAllocationView(
        code_text=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        dataset_id=item.dataset_id,
        priority=str(item.priority),
        contact_email=truncate(item.contact_email, 64),
        minimum=format(item.minimum, ".2f"),
        country_text=truncate(item.country, 64),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_replay_allocation_views(
    items: list[AdaptiveReplayAllocation],
) -> list[AdaptiveReplayAllocationView]:
    views: list[AdaptiveReplayAllocationView] = []
    for item in items:
        views.append(to_adaptive_replay_allocation_view(item))
    return views


def sum_adaptive_replay_allocation_view(view: AdaptiveReplayAllocationView) -> float:
    parsed_margin = float(view.margin)
    parsed_priority = int(view.priority)
    parsed_minimum = float(view.minimum)
    return parsed_margin + float(parsed_priority) + parsed_minimum


def adaptive_replay_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91457.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91457.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_replay_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_replay_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_replay_allocation_code(code: str) -> str:
    """Puts a adaptive replay allocation code in its canonical ARA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARA-"):
        return clean
    return f"ARA-{clean.replace(' ', '-')}"
