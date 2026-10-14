"""Scheduled partition plan preferences: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ScheduledPartitionPlanPreferenceStatus(StrEnum):
    """Where a scheduled partition plan preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledPartitionPlanPreference:
    """A scheduled partition plan preference as the partition plan team keeps it."""

    code: str
    name: str
    ceiling: float
    watermark: int
    drift: float
    status: ScheduledPartitionPlanPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledPartitionPlanPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledPartitionPlanPreferenceStatus) -> bool:
        match self.status:
            case ScheduledPartitionPlanPreferenceStatus.DRAFT:
                return next_ == ScheduledPartitionPlanPreferenceStatus.PENDING or next_ == ScheduledPartitionPlanPreferenceStatus.ACTIVE
            case ScheduledPartitionPlanPreferenceStatus.PENDING:
                return next_ == ScheduledPartitionPlanPreferenceStatus.ACTIVE or next_ == ScheduledPartitionPlanPreferenceStatus.SUSPENDED
            case ScheduledPartitionPlanPreferenceStatus.ACTIVE:
                match next_:
                    case ScheduledPartitionPlanPreferenceStatus.SUSPENDED:
                        return True
                return False
            case ScheduledPartitionPlanPreferenceStatus.SUSPENDED:
                return next_ == ScheduledPartitionPlanPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledPartitionPlanPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled partition plan preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled partition plan preference'} {self.code}"

    def effective_load(self) -> float:
        return round(self.ceiling + float(self.watermark), 2)

    def copy(self) -> ScheduledPartitionPlanPreference:
        return ScheduledPartitionPlanPreference(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            watermark=self.watermark,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_partition_plan_preference(code: str, name: str) -> ScheduledPartitionPlanPreference:
    """Starts a scheduled partition plan preference in status draft."""
    return ScheduledPartitionPlanPreference(
        code=code,
        name=name,
        ceiling=0.0,
        watermark=0,
        drift=0.0,
        status=ScheduledPartitionPlanPreferenceStatus.DRAFT,
    )


class ScheduledPartitionPlanPreferenceStore(Protocol):
    """Keeps scheduled partition plan preferences by code."""

    def find(self, code: str) -> ScheduledPartitionPlanPreference | None: ...

    def save(self, item: ScheduledPartitionPlanPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledPartitionPlanPreference]: ...


@dataclass
class MemoryScheduledPartitionPlanPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledPartitionPlanPreference]
    order: list[str]

    def find(self, code: str) -> ScheduledPartitionPlanPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledPartitionPlanPreference) -> None:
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

    def list(self) -> list[ScheduledPartitionPlanPreference]:
        out: list[ScheduledPartitionPlanPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_partition_plan_preference_store() -> ScheduledPartitionPlanPreferenceStore:
    return MemoryScheduledPartitionPlanPreferenceStore(items={}, order=[])


@dataclass
class CachedScheduledPartitionPlanPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledPartitionPlanPreferenceStore
    entries: dict[str, ScheduledPartitionPlanPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledPartitionPlanPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledPartitionPlanPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledPartitionPlanPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledPartitionPlanPreference]:
        return self.inner.list()


def new_cached_scheduled_partition_plan_preference_store(
    inner: MemoryScheduledPartitionPlanPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ScheduledPartitionPlanPreferenceStore:
    return CachedScheduledPartitionPlanPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledPartitionPlanPreferenceQuery:
    """Selects scheduled partition plan preferences. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledPartitionPlanPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledPartitionPlanPreference]) -> list[ScheduledPartitionPlanPreference]:
        matched: list[ScheduledPartitionPlanPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_partition_plan_preferences(
    store: ScheduledPartitionPlanPreferenceStore,
    query: ScheduledPartitionPlanPreferenceQuery,
) -> list[ScheduledPartitionPlanPreference]:
    return query.apply(store.list())


def scheduled_partition_plan_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_scheduled_partition_plan_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_partition_plan_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_partition_plan_preference(score: float) -> str:
    """Names the band a scheduled partition plan preference score falls in."""
    if score < 3.5:
        return "high"
    if score < 21.4:
        return "watch"
    if score < 77.0:
        return "medium"
    return "elevated"
