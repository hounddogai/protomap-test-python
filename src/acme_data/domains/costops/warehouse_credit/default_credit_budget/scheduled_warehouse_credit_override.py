"""Scheduled warehouse credit overrides: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledWarehouseCreditOverrideStatus(StrEnum):
    """Where a scheduled warehouse credit override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledWarehouseCreditOverride:
    """The record of a scheduled warehouse credit override and its current status."""

    code: str
    title: str
    maximum: float
    score: float
    budget: float
    status: ScheduledWarehouseCreditOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledWarehouseCreditOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledWarehouseCreditOverrideStatus) -> bool:
        match self.status:
            case ScheduledWarehouseCreditOverrideStatus.PLANNED:
                return next_ == ScheduledWarehouseCreditOverrideStatus.COMPLETED
            case ScheduledWarehouseCreditOverrideStatus.SCHEDULED:
                return next_ == ScheduledWarehouseCreditOverrideStatus.COMPLETED
            case ScheduledWarehouseCreditOverrideStatus.IN_PROGRESS:
                return next_ == ScheduledWarehouseCreditOverrideStatus.CANCELLED
            case ScheduledWarehouseCreditOverrideStatus.COMPLETED:
                return next_ == ScheduledWarehouseCreditOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledWarehouseCreditOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled warehouse credit override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled warehouse credit override'} {self.code}"

    def projected_load(self) -> float:
        return round(self.score + self.maximum, 2)

    def copy(self) -> ScheduledWarehouseCreditOverride:
        return ScheduledWarehouseCreditOverride(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            score=self.score,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_warehouse_credit_override(code: str, title: str) -> ScheduledWarehouseCreditOverride:
    """Starts a scheduled warehouse credit override in status planned."""
    return ScheduledWarehouseCreditOverride(
        code=code,
        title=title,
        maximum=0.0,
        score=0.0,
        budget=0.0,
        status=ScheduledWarehouseCreditOverrideStatus.PLANNED,
    )


class ScheduledWarehouseCreditOverrideStore(Protocol):
    """Keeps scheduled warehouse credit overrides by code."""

    def find(self, code: str) -> ScheduledWarehouseCreditOverride | None: ...

    def save(self, item: ScheduledWarehouseCreditOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledWarehouseCreditOverride]: ...


@dataclass
class MemoryScheduledWarehouseCreditOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledWarehouseCreditOverride]
    order: list[str]

    def find(self, code: str) -> ScheduledWarehouseCreditOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledWarehouseCreditOverride) -> None:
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

    def list(self) -> list[ScheduledWarehouseCreditOverride]:
        out: list[ScheduledWarehouseCreditOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_warehouse_credit_override_store() -> ScheduledWarehouseCreditOverrideStore:
    return MemoryScheduledWarehouseCreditOverrideStore(items={}, order=[])


@dataclass
class CachedScheduledWarehouseCreditOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledWarehouseCreditOverrideStore
    entries: dict[str, ScheduledWarehouseCreditOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledWarehouseCreditOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledWarehouseCreditOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledWarehouseCreditOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledWarehouseCreditOverride]:
        return self.inner.list()


def new_cached_scheduled_warehouse_credit_override_store(
    inner: MemoryScheduledWarehouseCreditOverrideStore,
    ttl: int,
    clock: Clock,
) -> ScheduledWarehouseCreditOverrideStore:
    return CachedScheduledWarehouseCreditOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledWarehouseCreditOverrideQuery:
    """Selects scheduled warehouse credit overrides. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledWarehouseCreditOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledWarehouseCreditOverride]) -> list[ScheduledWarehouseCreditOverride]:
        matched: list[ScheduledWarehouseCreditOverride] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_warehouse_credit_overrides(
    store: ScheduledWarehouseCreditOverrideStore,
    query: ScheduledWarehouseCreditOverrideQuery,
) -> list[ScheduledWarehouseCreditOverride]:
    return query.apply(store.list())


@dataclass
class ScheduledWarehouseCreditOverrideView:
    """How screens and exports show a scheduled warehouse credit override."""

    code_text: str
    title: str
    maximum_text: str
    score: str
    budget: str
    status_label: str


def to_scheduled_warehouse_credit_override_view(
    item: ScheduledWarehouseCreditOverride,
) -> ScheduledWarehouseCreditOverrideView:
    return ScheduledWarehouseCreditOverrideView(
        code_text=item.code,
        title=item.title,
        maximum_text=format(item.maximum, ".2f"),
        score=format(item.score, ".2f"),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_warehouse_credit_override_views(
    items: list[ScheduledWarehouseCreditOverride],
) -> list[ScheduledWarehouseCreditOverrideView]:
    views: list[ScheduledWarehouseCreditOverrideView] = []
    for item in items:
        views.append(to_scheduled_warehouse_credit_override_view(item))
    return views


def sum_scheduled_warehouse_credit_override_view(view: ScheduledWarehouseCreditOverrideView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_score = float(view.score)
    parsed_budget = float(view.budget)
    return parsed_maximum + parsed_score + parsed_budget


def scheduled_warehouse_credit_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_scheduled_warehouse_credit_override(score: float) -> str:
    """Names the band a scheduled warehouse credit override score falls in."""
    if score < 12.7:
        return "high"
    if score < 18.9:
        return "critical"
    return "elevated"


def scheduled_warehouse_credit_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
