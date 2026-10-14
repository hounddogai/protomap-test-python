"""Fallback storage tier preferences: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackStorageTierPreferenceStatus(StrEnum):
    """Where a fallback storage tier preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackStorageTierPreference:
    """A fallback storage tier preference. Its code is unique within a tenant."""

    code: str
    title: str
    retries: int
    visible: bool
    budget: float
    source: str
    status: FallbackStorageTierPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStorageTierPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackStorageTierPreferenceStatus) -> bool:
        match self.status:
            case FallbackStorageTierPreferenceStatus.IDLE:
                return next_ == FallbackStorageTierPreferenceStatus.STOPPED
            case FallbackStorageTierPreferenceStatus.WARMING:
                return next_ == FallbackStorageTierPreferenceStatus.READY or next_ == FallbackStorageTierPreferenceStatus.DRAINING
            case FallbackStorageTierPreferenceStatus.READY:
                match next_:
                    case FallbackStorageTierPreferenceStatus.DRAINING | FallbackStorageTierPreferenceStatus.STOPPED:
                        return True
                return False
            case FallbackStorageTierPreferenceStatus.DRAINING:
                return next_ == FallbackStorageTierPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: FallbackStorageTierPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback storage tier preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback storage tier preference'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.retries) + self.budget, 2)

    def copy(self) -> FallbackStorageTierPreference:
        return FallbackStorageTierPreference(
            code=self.code,
            title=self.title,
            retries=self.retries,
            visible=self.visible,
            budget=self.budget,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_storage_tier_preference(code: str, title: str) -> FallbackStorageTierPreference:
    """Starts a fallback storage tier preference in status idle."""
    return FallbackStorageTierPreference(
        code=code,
        title=title,
        retries=0,
        visible=False,
        budget=0.0,
        source="",
        status=FallbackStorageTierPreferenceStatus.IDLE,
    )


class FallbackStorageTierPreferenceStore(Protocol):
    """Keeps fallback storage tier preferences by code."""

    def find(self, code: str) -> FallbackStorageTierPreference | None: ...

    def save(self, item: FallbackStorageTierPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStorageTierPreference]: ...


@dataclass
class MemoryFallbackStorageTierPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStorageTierPreference]
    order: list[str]

    def find(self, code: str) -> FallbackStorageTierPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStorageTierPreference) -> None:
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

    def list(self) -> list[FallbackStorageTierPreference]:
        out: list[FallbackStorageTierPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_storage_tier_preference_store() -> FallbackStorageTierPreferenceStore:
    return MemoryFallbackStorageTierPreferenceStore(items={}, order=[])


@dataclass
class CachedFallbackStorageTierPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStorageTierPreferenceStore
    entries: dict[str, FallbackStorageTierPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStorageTierPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStorageTierPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStorageTierPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStorageTierPreference]:
        return self.inner.list()


def new_cached_fallback_storage_tier_preference_store(
    inner: MemoryFallbackStorageTierPreferenceStore,
    ttl: int,
    clock: Clock,
) -> FallbackStorageTierPreferenceStore:
    return CachedFallbackStorageTierPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStorageTierPreferenceQuery:
    """Selects fallback storage tier preferences. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStorageTierPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStorageTierPreference]) -> list[FallbackStorageTierPreference]:
        matched: list[FallbackStorageTierPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_storage_tier_preferences(
    store: FallbackStorageTierPreferenceStore,
    query: FallbackStorageTierPreferenceQuery,
) -> list[FallbackStorageTierPreference]:
    return query.apply(store.list())


@dataclass
class FallbackStorageTierPreferenceView:
    """How screens and exports show a fallback storage tier preference."""

    code: str
    title: str
    retries: str
    visible_text: str
    budget: str
    source: str
    status_label: str


def to_fallback_storage_tier_preference_view(
    item: FallbackStorageTierPreference,
) -> FallbackStorageTierPreferenceView:
    return FallbackStorageTierPreferenceView(
        code=item.code,
        title=truncate(item.title, 40),
        retries=str(item.retries),
        visible_text=f"{item.visible}",
        budget=format(item.budget, ".2f"),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_storage_tier_preference_views(
    items: list[FallbackStorageTierPreference],
) -> list[FallbackStorageTierPreferenceView]:
    views: list[FallbackStorageTierPreferenceView] = []
    for item in items:
        views.append(to_fallback_storage_tier_preference_view(item))
    return views


def sum_fallback_storage_tier_preference_view(view: FallbackStorageTierPreferenceView) -> float:
    parsed_retries = int(view.retries)
    parsed_budget = float(view.budget)
    return float(parsed_retries) + parsed_budget


def fallback_storage_tier_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def fallback_storage_tier_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80098.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80098.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_storage_tier_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-storage-tier-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_fallback_storage_tier_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
