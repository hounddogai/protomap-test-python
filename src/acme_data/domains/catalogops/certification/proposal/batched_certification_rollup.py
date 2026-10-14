"""Batched certification rollups: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedCertificationRollupStatus(StrEnum):
    """Where a batched certification rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedCertificationRollup:
    """A batched certification rollup as the certification team keeps it."""

    code: str
    label: str
    description: str
    ends_at: int
    row_count: int
    expires_at: int
    segment: str
    reviewer: str
    cost: float
    status: BatchedCertificationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedCertificationRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedCertificationRollupStatus) -> bool:
        match self.status:
            case BatchedCertificationRollupStatus.DRAFT:
                return next_ == BatchedCertificationRollupStatus.ACTIVE or next_ == BatchedCertificationRollupStatus.SUSPENDED
            case BatchedCertificationRollupStatus.PENDING:
                return next_ == BatchedCertificationRollupStatus.ACTIVE or next_ == BatchedCertificationRollupStatus.CLOSED
            case BatchedCertificationRollupStatus.ACTIVE:
                return next_ == BatchedCertificationRollupStatus.SUSPENDED or next_ == BatchedCertificationRollupStatus.CLOSED
            case BatchedCertificationRollupStatus.SUSPENDED:
                return next_ == BatchedCertificationRollupStatus.CLOSED
        return False

    def move_to(self, next_: BatchedCertificationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched certification rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'batched certification rollup'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.row_count) - float(self.expires_at), 2)

    def copy(self) -> BatchedCertificationRollup:
        return BatchedCertificationRollup(
            code=self.code,
            label=self.label,
            description=self.description,
            ends_at=self.ends_at,
            row_count=self.row_count,
            expires_at=self.expires_at,
            segment=self.segment,
            reviewer=self.reviewer,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_certification_rollup(code: str, label: str) -> BatchedCertificationRollup:
    """Starts a batched certification rollup in status draft."""
    return BatchedCertificationRollup(
        code=code,
        label=label,
        description="",
        ends_at=0,
        row_count=0,
        expires_at=0,
        segment="",
        reviewer="",
        cost=0.0,
        status=BatchedCertificationRollupStatus.DRAFT,
    )


class BatchedCertificationRollupStore(Protocol):
    """Keeps batched certification rollups by code."""

    def find(self, code: str) -> BatchedCertificationRollup | None: ...

    def save(self, item: BatchedCertificationRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedCertificationRollup]: ...


@dataclass
class MemoryBatchedCertificationRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedCertificationRollup]
    order: list[str]

    def find(self, code: str) -> BatchedCertificationRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedCertificationRollup) -> None:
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

    def list(self) -> list[BatchedCertificationRollup]:
        out: list[BatchedCertificationRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_certification_rollup_store() -> BatchedCertificationRollupStore:
    return MemoryBatchedCertificationRollupStore(items={}, order=[])


@dataclass
class CachedBatchedCertificationRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedCertificationRollupStore
    entries: dict[str, BatchedCertificationRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedCertificationRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedCertificationRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedCertificationRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedCertificationRollup]:
        return self.inner.list()


def new_cached_batched_certification_rollup_store(
    inner: MemoryBatchedCertificationRollupStore,
    ttl: int,
    clock: Clock,
) -> BatchedCertificationRollupStore:
    return CachedBatchedCertificationRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedCertificationRollupQuery:
    """Selects batched certification rollups. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedCertificationRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedCertificationRollup]) -> list[BatchedCertificationRollup]:
        matched: list[BatchedCertificationRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_certification_rollups(
    store: BatchedCertificationRollupStore,
    query: BatchedCertificationRollupQuery,
) -> list[BatchedCertificationRollup]:
    return query.apply(store.list())


class BatchedCertificationRollupFactor(Protocol):
    """One step of the batched certification rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedCertificationRollup, value: float) -> float: ...


@dataclass
class CapBatchedCertificationRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedCertificationRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumBatchedCertificationRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedCertificationRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedCertificationRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedCertificationRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedCertificationRollupEngine:
    """Runs the batched certification rollup steps in order and keeps a trace of each."""

    steps: list[BatchedCertificationRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedCertificationRollup) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedCertificationRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_certification_rollup_engine() -> BatchedCertificationRollupEngine:
    return BatchedCertificationRollupEngine(
        steps=[CapBatchedCertificationRollupAdjuster(cap=48120.0), MinimumBatchedCertificationRollupAdjuster(minimum=13.0), RoundingBatchedCertificationRollupAdjuster(step=5.0)],
        trace=[],
        floor=3.8,
        ceiling=13307.9,
    )


def batched_certification_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_batched_certification_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
