"""Replay adjustments: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ReplayAdjustmentStatus(StrEnum):
    """Where a replay adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ReplayAdjustment:
    """One replay adjustment, with what the planners need to act on it."""

    code: str
    name: str
    null_ratio: float
    description: str
    created_at: int
    category: str
    summary: str
    model_id: str
    watermark: int
    ceiling: float
    attempts: int
    status: ReplayAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ReplayAdjustmentStatus) -> bool:
        match self.status:
            case ReplayAdjustmentStatus.OPEN:
                match next_:
                    case ReplayAdjustmentStatus.IN_REVIEW:
                        return True
                return False
            case ReplayAdjustmentStatus.IN_REVIEW:
                match next_:
                    case ReplayAdjustmentStatus.RESOLVED | ReplayAdjustmentStatus.REOPENED:
                        return True
                return False
            case ReplayAdjustmentStatus.RESOLVED:
                return next_ == ReplayAdjustmentStatus.REOPENED or next_ == ReplayAdjustmentStatus.ARCHIVED
            case ReplayAdjustmentStatus.REOPENED:
                return next_ == ReplayAdjustmentStatus.ARCHIVED
        return False

    def move_to(self, next_: ReplayAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(self.ceiling - float(self.attempts), 2)

    def copy(self) -> ReplayAdjustment:
        return ReplayAdjustment(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            description=self.description,
            created_at=self.created_at,
            category=self.category,
            summary=self.summary,
            model_id=self.model_id,
            watermark=self.watermark,
            ceiling=self.ceiling,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_replay_adjustment(code: str, name: str) -> ReplayAdjustment:
    """Starts a replay adjustment in status open."""
    return ReplayAdjustment(
        code=code,
        name=name,
        null_ratio=0.0,
        description="",
        created_at=0,
        category="",
        summary="",
        model_id="",
        watermark=0,
        ceiling=0.0,
        attempts=0,
        status=ReplayAdjustmentStatus.OPEN,
    )


class ReplayAdjustmentStore(Protocol):
    """Keeps replay adjustments by code."""

    def find(self, code: str) -> ReplayAdjustment | None: ...

    def save(self, item: ReplayAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayAdjustment]: ...


@dataclass
class MemoryReplayAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayAdjustment]
    order: list[str]

    def find(self, code: str) -> ReplayAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayAdjustment) -> None:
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

    def list(self) -> list[ReplayAdjustment]:
        out: list[ReplayAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_adjustment_store() -> ReplayAdjustmentStore:
    return MemoryReplayAdjustmentStore(items={}, order=[])


@dataclass
class CachedReplayAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayAdjustmentStore
    entries: dict[str, ReplayAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayAdjustment]:
        return self.inner.list()


def new_cached_replay_adjustment_store(
    inner: MemoryReplayAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ReplayAdjustmentStore:
    return CachedReplayAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayAdjustmentQuery:
    """Selects replay adjustments. Empty fields match all."""

    category: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayAdjustment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayAdjustment]) -> list[ReplayAdjustment]:
        matched: list[ReplayAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_adjustments(store: ReplayAdjustmentStore, query: ReplayAdjustmentQuery) -> list[ReplayAdjustment]:
    return query.apply(store.list())


@dataclass
class ReplayAdjustmentView:
    """How screens and exports show a replay adjustment."""

    code_text: str
    name_text: str
    null_ratio: str
    description_text: str
    created_at_text: str
    category_text: str
    summary: str
    model_id_text: str
    watermark: str
    ceiling: str
    attempts_text: str
    status_label: str


def to_replay_adjustment_view(item: ReplayAdjustment) -> ReplayAdjustmentView:
    return ReplayAdjustmentView(
        code_text=item.code,
        name_text=truncate(item.name, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        description_text=item.description,
        created_at_text=str(item.created_at),
        category_text=truncate(item.category, 80),
        summary=item.summary,
        model_id_text=item.model_id,
        watermark=str(item.watermark),
        ceiling=format(item.ceiling, ".2f"),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_replay_adjustment_views(items: list[ReplayAdjustment]) -> list[ReplayAdjustmentView]:
    views: list[ReplayAdjustmentView] = []
    for item in items:
        views.append(to_replay_adjustment_view(item))
    return views


def sum_replay_adjustment_view(view: ReplayAdjustmentView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_created_at = int(view.created_at_text)
    parsed_watermark = int(view.watermark)
    return parsed_null_ratio + float(parsed_created_at) + float(parsed_watermark)


def replay_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def replay_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53567.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53567.0:
            break
        spent += amount
        accepted += 1
    return accepted
