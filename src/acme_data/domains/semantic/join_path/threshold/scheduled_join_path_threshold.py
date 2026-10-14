"""Scheduled join path thresholds: the record, its stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_entry.capped_join_path_entry import (
    CappedJoinPathEntry,
    capped_join_path_entry_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledJoinPathThresholdStatus(StrEnum):
    """Where a scheduled join path threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledJoinPathThreshold:
    """A scheduled join path threshold as the join path team keeps it."""

    code: str
    label: str
    weight: float
    region: str
    batch_size: int
    reviewer: str
    rate: float
    drift: float
    budget: float
    updated_at: int
    status: ScheduledJoinPathThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledJoinPathThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledJoinPathThresholdStatus) -> bool:
        match self.status:
            case ScheduledJoinPathThresholdStatus.IDLE:
                return next_ == ScheduledJoinPathThresholdStatus.WARMING or next_ == ScheduledJoinPathThresholdStatus.DRAINING
            case ScheduledJoinPathThresholdStatus.WARMING:
                return next_ == ScheduledJoinPathThresholdStatus.STOPPED
            case ScheduledJoinPathThresholdStatus.READY:
                return next_ == ScheduledJoinPathThresholdStatus.DRAINING or next_ == ScheduledJoinPathThresholdStatus.STOPPED
            case ScheduledJoinPathThresholdStatus.DRAINING:
                match next_:
                    case ScheduledJoinPathThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledJoinPathThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled join path threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(self.drift * self.weight, 2)

    def copy(self) -> ScheduledJoinPathThreshold:
        return ScheduledJoinPathThreshold(
            code=self.code,
            label=self.label,
            weight=self.weight,
            region=self.region,
            batch_size=self.batch_size,
            reviewer=self.reviewer,
            rate=self.rate,
            drift=self.drift,
            budget=self.budget,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_join_path_threshold(code: str, label: str) -> ScheduledJoinPathThreshold:
    """Starts a scheduled join path threshold in status idle."""
    return ScheduledJoinPathThreshold(
        code=code,
        label=label,
        weight=0.0,
        region="",
        batch_size=0,
        reviewer="",
        rate=0.0,
        drift=0.0,
        budget=0.0,
        updated_at=0,
        status=ScheduledJoinPathThresholdStatus.IDLE,
    )


class ScheduledJoinPathThresholdStore(Protocol):
    """Keeps scheduled join path thresholds by code."""

    def find(self, code: str) -> ScheduledJoinPathThreshold | None: ...

    def save(self, item: ScheduledJoinPathThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledJoinPathThreshold]: ...


@dataclass
class MemoryScheduledJoinPathThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledJoinPathThreshold]
    order: list[str]

    def find(self, code: str) -> ScheduledJoinPathThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledJoinPathThreshold) -> None:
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

    def list(self) -> list[ScheduledJoinPathThreshold]:
        out: list[ScheduledJoinPathThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_join_path_threshold_store() -> ScheduledJoinPathThresholdStore:
    return MemoryScheduledJoinPathThresholdStore(items={}, order=[])


@dataclass
class CachedScheduledJoinPathThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledJoinPathThresholdStore
    entries: dict[str, ScheduledJoinPathThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledJoinPathThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledJoinPathThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledJoinPathThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledJoinPathThreshold]:
        return self.inner.list()


def new_cached_scheduled_join_path_threshold_store(
    inner: MemoryScheduledJoinPathThresholdStore,
    ttl: int,
    clock: Clock,
) -> ScheduledJoinPathThresholdStore:
    return CachedScheduledJoinPathThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledJoinPathThresholdQuery:
    """Selects scheduled join path thresholds. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledJoinPathThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledJoinPathThreshold]) -> list[ScheduledJoinPathThreshold]:
        matched: list[ScheduledJoinPathThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_join_path_thresholds(
    store: ScheduledJoinPathThresholdStore,
    query: ScheduledJoinPathThresholdQuery,
) -> list[ScheduledJoinPathThreshold]:
    return query.apply(store.list())


@dataclass
class ScheduledJoinPathThresholdView:
    """How screens and exports show a scheduled join path threshold."""

    code: str
    label: str
    weight: str
    region_text: str
    batch_size: str
    reviewer_text: str
    rate_text: str
    drift: str
    budget: str
    updated_at: str
    status_label: str


def to_scheduled_join_path_threshold_view(item: ScheduledJoinPathThreshold) -> ScheduledJoinPathThresholdView:
    return ScheduledJoinPathThresholdView(
        code=item.code,
        label=item.label,
        weight=format(item.weight, ".2f"),
        region_text=item.region,
        batch_size=str(item.batch_size),
        reviewer_text=item.reviewer,
        rate_text=format(item.rate, ".2f"),
        drift=format(item.drift, ".2f"),
        budget=format(item.budget, ".2f"),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_join_path_threshold_views(
    items: list[ScheduledJoinPathThreshold],
) -> list[ScheduledJoinPathThresholdView]:
    views: list[ScheduledJoinPathThresholdView] = []
    for item in items:
        views.append(to_scheduled_join_path_threshold_view(item))
    return views


def sum_scheduled_join_path_threshold_view(view: ScheduledJoinPathThresholdView) -> float:
    parsed_weight = float(view.weight)
    parsed_batch_size = int(view.batch_size)
    parsed_rate = float(view.rate_text)
    return parsed_weight + float(parsed_batch_size) + parsed_rate


def normalize_scheduled_join_path_threshold_code(code: str) -> str:
    """Puts a scheduled join path threshold code in its canonical SJPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SJPT-"):
        return clean
    return f"SJPT-{clean.replace(' ', '-')}"


def scheduled_join_path_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48946.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48946.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_join_path_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_join_path_entries_for_threshold(items: list[CappedJoinPathEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_scheduled_join_path_thresholds_from_entry(
    items: list[CappedJoinPathEntry],
) -> list[ScheduledJoinPathThreshold]:
    out: list[ScheduledJoinPathThreshold] = []
    for item in items:
        derived = new_scheduled_join_path_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_scheduled_join_path_threshold(item: ScheduledJoinPathThreshold) -> float:
    return capped_join_path_entry_weight(8, True)
