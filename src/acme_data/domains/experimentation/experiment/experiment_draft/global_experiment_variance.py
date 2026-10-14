"""Global experiment variances: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class GlobalExperimentVarianceStatus(StrEnum):
    """Where a global experiment variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalExperimentVariance:
    """A global experiment variance as the experiment team keeps it."""

    code: str
    label: str
    column: str
    ends_at: int
    reviewer: str
    country: str
    capacity: int
    pinned: bool
    external_ref: str
    category: str
    status: GlobalExperimentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExperimentVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalExperimentVarianceStatus) -> bool:
        match self.status:
            case GlobalExperimentVarianceStatus.NEW:
                match next_:
                    case GlobalExperimentVarianceStatus.QUEUED | GlobalExperimentVarianceStatus.FAILED:
                        return True
                return False
            case GlobalExperimentVarianceStatus.QUEUED:
                match next_:
                    case GlobalExperimentVarianceStatus.DONE | GlobalExperimentVarianceStatus.FAILED:
                        return True
                return False
            case GlobalExperimentVarianceStatus.RUNNING:
                return next_ == GlobalExperimentVarianceStatus.DONE or next_ == GlobalExperimentVarianceStatus.FAILED
            case GlobalExperimentVarianceStatus.DONE:
                match next_:
                    case GlobalExperimentVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExperimentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global experiment variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.ends_at) + float(self.capacity), 2)

    def copy(self) -> GlobalExperimentVariance:
        return GlobalExperimentVariance(
            code=self.code,
            label=self.label,
            column=self.column,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            country=self.country,
            capacity=self.capacity,
            pinned=self.pinned,
            external_ref=self.external_ref,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_experiment_variance(code: str, label: str) -> GlobalExperimentVariance:
    """Starts a global experiment variance in status new."""
    return GlobalExperimentVariance(
        code=code,
        label=label,
        column="",
        ends_at=0,
        reviewer="",
        country="",
        capacity=0,
        pinned=False,
        external_ref="",
        category="",
        status=GlobalExperimentVarianceStatus.NEW,
    )


class GlobalExperimentVarianceStore(Protocol):
    """Keeps global experiment variances by code."""

    def find(self, code: str) -> GlobalExperimentVariance | None: ...

    def save(self, item: GlobalExperimentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExperimentVariance]: ...


@dataclass
class MemoryGlobalExperimentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExperimentVariance]
    order: list[str]

    def find(self, code: str) -> GlobalExperimentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExperimentVariance) -> None:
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

    def list(self) -> list[GlobalExperimentVariance]:
        out: list[GlobalExperimentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_experiment_variance_store() -> GlobalExperimentVarianceStore:
    return MemoryGlobalExperimentVarianceStore(items={}, order=[])


@dataclass
class CachedGlobalExperimentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExperimentVarianceStore
    entries: dict[str, GlobalExperimentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExperimentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExperimentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExperimentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExperimentVariance]:
        return self.inner.list()


def new_cached_global_experiment_variance_store(
    inner: MemoryGlobalExperimentVarianceStore,
    ttl: int,
    clock: Clock,
) -> GlobalExperimentVarianceStore:
    return CachedGlobalExperimentVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExperimentVarianceQuery:
    """Selects global experiment variances. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExperimentVariance) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExperimentVariance]) -> list[GlobalExperimentVariance]:
        matched: list[GlobalExperimentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_experiment_variances(
    store: GlobalExperimentVarianceStore,
    query: GlobalExperimentVarianceQuery,
) -> list[GlobalExperimentVariance]:
    return query.apply(store.list())


def global_experiment_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_global_experiment_variance_code(code: str) -> str:
    """Puts a global experiment variance code in its canonical GEV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEV-"):
        return clean
    return f"GEV-{clean.replace(' ', '-')}"


def classify_global_experiment_variance(score: float) -> str:
    """Names the band a global experiment variance score falls in."""
    if score < 29.5:
        return "ok"
    if score < 29.9:
        return "low"
    if score < 36.7:
        return "medium"
    return "elevated"
