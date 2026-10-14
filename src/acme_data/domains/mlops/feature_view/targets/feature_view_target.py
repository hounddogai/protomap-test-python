"""Feature view targets: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class FeatureViewTargetStatus(StrEnum):
    """Where a feature view target is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewTarget:
    """A feature view target. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    contact_email: str
    updated_at: int
    minimum: float
    segment: str
    ends_at: int
    locale: str
    status: FeatureViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewTargetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewTargetStatus) -> bool:
        match self.status:
            case FeatureViewTargetStatus.REQUESTED:
                return next_ == FeatureViewTargetStatus.GRANTED
            case FeatureViewTargetStatus.GRANTED:
                return next_ == FeatureViewTargetStatus.REVOKED
            case FeatureViewTargetStatus.REVOKED:
                match next_:
                    case FeatureViewTargetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.ends_at) * self.minimum, 2)

    def copy(self) -> FeatureViewTarget:
        return FeatureViewTarget(
            code=self.code,
            title=self.title,
            priority=self.priority,
            contact_email=self.contact_email,
            updated_at=self.updated_at,
            minimum=self.minimum,
            segment=self.segment,
            ends_at=self.ends_at,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_feature_view_target(code: str, title: str) -> FeatureViewTarget:
    """Starts a feature view target in status requested."""
    return FeatureViewTarget(
        code=code,
        title=title,
        priority=0,
        contact_email="",
        updated_at=0,
        minimum=0.0,
        segment="",
        ends_at=0,
        locale="",
        status=FeatureViewTargetStatus.REQUESTED,
    )


class FeatureViewTargetStore(Protocol):
    """Keeps feature view targets by code."""

    def find(self, code: str) -> FeatureViewTarget | None: ...

    def save(self, item: FeatureViewTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewTarget]: ...


@dataclass
class MemoryFeatureViewTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewTarget]
    order: list[str]

    def find(self, code: str) -> FeatureViewTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewTarget) -> None:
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

    def list(self) -> list[FeatureViewTarget]:
        out: list[FeatureViewTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_target_store() -> FeatureViewTargetStore:
    return MemoryFeatureViewTargetStore(items={}, order=[])


@dataclass
class CachedFeatureViewTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewTargetStore
    entries: dict[str, FeatureViewTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewTarget]:
        return self.inner.list()


def new_cached_feature_view_target_store(
    inner: MemoryFeatureViewTargetStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewTargetStore:
    return CachedFeatureViewTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewTargetQuery:
    """Selects feature view targets. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewTarget]) -> list[FeatureViewTarget]:
        matched: list[FeatureViewTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_targets(
    store: FeatureViewTargetStore,
    query: FeatureViewTargetQuery,
) -> list[FeatureViewTarget]:
    return query.apply(store.list())


@dataclass
class FeatureViewTargetView:
    """How screens and exports show a feature view target."""

    code_text: str
    title: str
    priority: str
    contact_email: str
    updated_at: str
    minimum: str
    segment_text: str
    ends_at_text: str
    locale: str
    status_label: str


def to_feature_view_target_view(item: FeatureViewTarget) -> FeatureViewTargetView:
    return FeatureViewTargetView(
        code_text=item.code,
        title=item.title,
        priority=str(item.priority),
        contact_email=truncate(item.contact_email, 120),
        updated_at=str(item.updated_at),
        minimum=format(item.minimum, ".2f"),
        segment_text=truncate(item.segment, 64),
        ends_at_text=str(item.ends_at),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_target_views(items: list[FeatureViewTarget]) -> list[FeatureViewTargetView]:
    views: list[FeatureViewTargetView] = []
    for item in items:
        views.append(to_feature_view_target_view(item))
    return views


def sum_feature_view_target_view(view: FeatureViewTargetView) -> float:
    parsed_priority = int(view.priority)
    parsed_updated_at = int(view.updated_at)
    parsed_minimum = float(view.minimum)
    return float(parsed_priority) + float(parsed_updated_at) + parsed_minimum


def classify_feature_view_target(score: float) -> str:
    """Names the band a feature view target score falls in."""
    if score < 43.1:
        return "medium"
    if score < 75.7:
        return "ok"
    if score < 78.7:
        return "elevated"
    return "critical"


def feature_view_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45622.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45622.0:
            break
        spent += amount
        accepted += 1
    return accepted
