"""Cursor rollups: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class CursorRollupStatus(StrEnum):
    """Where a cursor rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CursorRollup:
    """A cursor rollup as the cursor team keeps it."""

    code: str
    label: str
    expires_at: int
    ends_at: int
    category: str
    partition: str
    rate: float
    window_days: int
    status: CursorRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CursorRollupStatus) -> bool:
        match self.status:
            case CursorRollupStatus.IDLE:
                match next_:
                    case CursorRollupStatus.WARMING | CursorRollupStatus.STOPPED:
                        return True
                return False
            case CursorRollupStatus.WARMING:
                match next_:
                    case CursorRollupStatus.READY | CursorRollupStatus.STOPPED:
                        return True
                return False
            case CursorRollupStatus.READY:
                match next_:
                    case CursorRollupStatus.DRAINING | CursorRollupStatus.STOPPED:
                        return True
                return False
            case CursorRollupStatus.DRAINING:
                match next_:
                    case CursorRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.expires_at) * float(self.ends_at), 2)

    def copy(self) -> CursorRollup:
        return CursorRollup(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            ends_at=self.ends_at,
            category=self.category,
            partition=self.partition,
            rate=self.rate,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_cursor_rollup(code: str, label: str) -> CursorRollup:
    """Starts a cursor rollup in status idle."""
    return CursorRollup(
        code=code,
        label=label,
        expires_at=0,
        ends_at=0,
        category="",
        partition="",
        rate=0.0,
        window_days=0,
        status=CursorRollupStatus.IDLE,
    )


class CursorRollupStore(Protocol):
    """Keeps cursor rollups by code."""

    def find(self, code: str) -> CursorRollup | None: ...

    def save(self, item: CursorRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorRollup]: ...


@dataclass
class MemoryCursorRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorRollup]
    order: list[str]

    def find(self, code: str) -> CursorRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorRollup) -> None:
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

    def list(self) -> list[CursorRollup]:
        out: list[CursorRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_rollup_store() -> CursorRollupStore:
    return MemoryCursorRollupStore(items={}, order=[])


@dataclass
class CachedCursorRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorRollupStore
    entries: dict[str, CursorRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorRollup]:
        return self.inner.list()


def new_cached_cursor_rollup_store(inner: MemoryCursorRollupStore, ttl: int, clock: Clock) -> CursorRollupStore:
    return CachedCursorRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorRollupQuery:
    """Selects cursor rollups. Empty fields match all."""

    category: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorRollup) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorRollup]) -> list[CursorRollup]:
        matched: list[CursorRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_rollups(store: CursorRollupStore, query: CursorRollupQuery) -> list[CursorRollup]:
    return query.apply(store.list())


@dataclass
class CursorRollupView:
    """How screens and exports show a cursor rollup."""

    code_text: str
    label: str
    expires_at: str
    ends_at: str
    category_text: str
    partition: str
    rate_text: str
    window_days: str
    status_label: str


def to_cursor_rollup_view(item: CursorRollup) -> CursorRollupView:
    return CursorRollupView(
        code_text=item.code,
        label=item.label,
        expires_at=str(item.expires_at),
        ends_at=str(item.ends_at),
        category_text=item.category,
        partition=item.partition,
        rate_text=format(item.rate, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_rollup_views(items: list[CursorRollup]) -> list[CursorRollupView]:
    views: list[CursorRollupView] = []
    for item in items:
        views.append(to_cursor_rollup_view(item))
    return views


def sum_cursor_rollup_view(view: CursorRollupView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_ends_at = int(view.ends_at)
    parsed_rate = float(view.rate_text)
    return float(parsed_expires_at) + float(parsed_ends_at) + parsed_rate


def cursor_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def cursor_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
