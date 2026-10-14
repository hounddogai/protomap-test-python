"""Scheduled shadow overrides: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_record.scheduled_shadow_record import ScheduledShadowRecord
from acme_data.domains.mlops.shadow.shadow_record.weighted_shadow_assignment import (
    weighted_shadow_assignment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class ScheduledShadowOverrideStatus(StrEnum):
    """Where a scheduled shadow override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledShadowOverride:
    """A scheduled shadow override. Its code is unique within a tenant."""

    code: str
    title: str
    row_count: int
    budget: float
    null_ratio: float
    priority: int
    status: ScheduledShadowOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledShadowOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledShadowOverrideStatus) -> bool:
        match self.status:
            case ScheduledShadowOverrideStatus.PLANNED:
                return next_ == ScheduledShadowOverrideStatus.SCHEDULED or next_ == ScheduledShadowOverrideStatus.CANCELLED
            case ScheduledShadowOverrideStatus.SCHEDULED:
                match next_:
                    case ScheduledShadowOverrideStatus.COMPLETED | ScheduledShadowOverrideStatus.CANCELLED:
                        return True
                return False
            case ScheduledShadowOverrideStatus.IN_PROGRESS:
                match next_:
                    case ScheduledShadowOverrideStatus.CANCELLED:
                        return True
                return False
            case ScheduledShadowOverrideStatus.COMPLETED:
                match next_:
                    case ScheduledShadowOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledShadowOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled shadow override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.null_ratio - float(self.priority), 2)

    def copy(self) -> ScheduledShadowOverride:
        return ScheduledShadowOverride(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            budget=self.budget,
            null_ratio=self.null_ratio,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_shadow_override(code: str, title: str) -> ScheduledShadowOverride:
    """Starts a scheduled shadow override in status planned."""
    return ScheduledShadowOverride(
        code=code,
        title=title,
        row_count=0,
        budget=0.0,
        null_ratio=0.0,
        priority=0,
        status=ScheduledShadowOverrideStatus.PLANNED,
    )


class ScheduledShadowOverrideStore(Protocol):
    """Keeps scheduled shadow overrides by code."""

    def find(self, code: str) -> ScheduledShadowOverride | None: ...

    def save(self, item: ScheduledShadowOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledShadowOverride]: ...


@dataclass
class MemoryScheduledShadowOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledShadowOverride]
    order: list[str]

    def find(self, code: str) -> ScheduledShadowOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledShadowOverride) -> None:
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

    def list(self) -> list[ScheduledShadowOverride]:
        out: list[ScheduledShadowOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_shadow_override_store() -> ScheduledShadowOverrideStore:
    return MemoryScheduledShadowOverrideStore(items={}, order=[])


@dataclass
class CachedScheduledShadowOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledShadowOverrideStore
    entries: dict[str, ScheduledShadowOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledShadowOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledShadowOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledShadowOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledShadowOverride]:
        return self.inner.list()


def new_cached_scheduled_shadow_override_store(
    inner: MemoryScheduledShadowOverrideStore,
    ttl: int,
    clock: Clock,
) -> ScheduledShadowOverrideStore:
    return CachedScheduledShadowOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledShadowOverrideQuery:
    """Selects scheduled shadow overrides. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledShadowOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledShadowOverride]) -> list[ScheduledShadowOverride]:
        matched: list[ScheduledShadowOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_shadow_overrides(
    store: ScheduledShadowOverrideStore,
    query: ScheduledShadowOverrideQuery,
) -> list[ScheduledShadowOverride]:
    return query.apply(store.list())


@dataclass
class ScheduledShadowOverrideView:
    """How screens and exports show a scheduled shadow override."""

    code: str
    title: str
    row_count: str
    budget: str
    null_ratio_text: str
    priority: str
    status_label: str


def to_scheduled_shadow_override_view(item: ScheduledShadowOverride) -> ScheduledShadowOverrideView:
    return ScheduledShadowOverrideView(
        code=truncate(item.code, 64),
        title=item.title,
        row_count=str(item.row_count),
        budget=format(item.budget, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_shadow_override_views(items: list[ScheduledShadowOverride]) -> list[ScheduledShadowOverrideView]:
    views: list[ScheduledShadowOverrideView] = []
    for item in items:
        views.append(to_scheduled_shadow_override_view(item))
    return views


def sum_scheduled_shadow_override_view(view: ScheduledShadowOverrideView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_budget = float(view.budget)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_row_count) + parsed_budget + parsed_null_ratio


def normalize_scheduled_shadow_override_code(code: str) -> str:
    """Puts a scheduled shadow override code in its canonical SSO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSO-"):
        return clean
    return f"SSO-{clean.replace(' ', '-')}"


def classify_scheduled_shadow_override(score: float) -> str:
    """Names the band a scheduled shadow override score falls in."""
    if score < 32.7:
        return "watch"
    if score < 71.2:
        return "minimal"
    return "medium"


def summarize_scheduled_shadow_records_for_override(items: list[ScheduledShadowRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_scheduled_shadow_overrides_from_record(
    items: list[ScheduledShadowRecord],
) -> list[ScheduledShadowOverride]:
    out: list[ScheduledShadowOverride] = []
    for item in items:
        derived = new_scheduled_shadow_override(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_scheduled_shadow_override(item: ScheduledShadowOverride) -> str:
    return weighted_shadow_assignment_bucket(item.weighted_load())
