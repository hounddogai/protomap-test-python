"""Backfill adjustments: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.score.regional_cursor_audit import RegionalCursorAudit
from acme_data.domains.ingestion.cursor.score.weighted_cursor_milestone import (
    normalize_weighted_cursor_milestone_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class BackfillAdjustmentStatus(StrEnum):
    """Where a backfill adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BackfillAdjustment:
    """One backfill adjustment, with what the planners need to act on it."""

    code: str
    title: str
    summary: str
    channel: str
    batch_size: int
    updated_at: int
    budget: float
    approved: bool
    attempts: int
    null_ratio: float
    status: BackfillAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BackfillAdjustmentStatus) -> bool:
        match self.status:
            case BackfillAdjustmentStatus.NEW:
                return next_ == BackfillAdjustmentStatus.QUEUED
            case BackfillAdjustmentStatus.QUEUED:
                return next_ == BackfillAdjustmentStatus.RUNNING or next_ == BackfillAdjustmentStatus.FAILED
            case BackfillAdjustmentStatus.RUNNING:
                match next_:
                    case BackfillAdjustmentStatus.FAILED:
                        return True
                return False
            case BackfillAdjustmentStatus.DONE:
                match next_:
                    case BackfillAdjustmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.updated_at) - float(self.batch_size), 2)

    def copy(self) -> BackfillAdjustment:
        return BackfillAdjustment(
            code=self.code,
            title=self.title,
            summary=self.summary,
            channel=self.channel,
            batch_size=self.batch_size,
            updated_at=self.updated_at,
            budget=self.budget,
            approved=self.approved,
            attempts=self.attempts,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_backfill_adjustment(code: str, title: str) -> BackfillAdjustment:
    """Starts a backfill adjustment in status new."""
    return BackfillAdjustment(
        code=code,
        title=title,
        summary="",
        channel="",
        batch_size=0,
        updated_at=0,
        budget=0.0,
        approved=False,
        attempts=0,
        null_ratio=0.0,
        status=BackfillAdjustmentStatus.NEW,
    )


class BackfillAdjustmentStore(Protocol):
    """Keeps backfill adjustments by code."""

    def find(self, code: str) -> BackfillAdjustment | None: ...

    def save(self, item: BackfillAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillAdjustment]: ...


@dataclass
class MemoryBackfillAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillAdjustment]
    order: list[str]

    def find(self, code: str) -> BackfillAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillAdjustment) -> None:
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

    def list(self) -> list[BackfillAdjustment]:
        out: list[BackfillAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_adjustment_store() -> BackfillAdjustmentStore:
    return MemoryBackfillAdjustmentStore(items={}, order=[])


@dataclass
class CachedBackfillAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillAdjustmentStore
    entries: dict[str, BackfillAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillAdjustment]:
        return self.inner.list()


def new_cached_backfill_adjustment_store(
    inner: MemoryBackfillAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> BackfillAdjustmentStore:
    return CachedBackfillAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BackfillAdjustmentQuery:
    """Selects backfill adjustments. Empty fields match all."""

    channel: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillAdjustment]) -> list[BackfillAdjustment]:
        matched: list[BackfillAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_adjustments(
    store: BackfillAdjustmentStore,
    query: BackfillAdjustmentQuery,
) -> list[BackfillAdjustment]:
    return query.apply(store.list())


def classify_backfill_adjustment(score: float) -> str:
    """Names the band a backfill adjustment score falls in."""
    if score < 52.9:
        return "ok"
    if score < 69.4:
        return "watch"
    return "critical"


def backfill_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def backfill_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_cursor_audits_for_adjustment(items: list[RegionalCursorAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_backfill_adjustments_from_audit(items: list[RegionalCursorAudit]) -> list[BackfillAdjustment]:
    out: list[BackfillAdjustment] = []
    for item in items:
        derived = new_backfill_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_backfill_adjustment(item: BackfillAdjustment) -> str:
    return normalize_weighted_cursor_milestone_code(item.code)
