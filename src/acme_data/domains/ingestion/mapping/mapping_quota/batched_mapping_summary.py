"""Batched mapping summaries: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class BatchedMappingSummaryStatus(StrEnum):
    """Where a batched mapping summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedMappingSummary:
    """The record of a batched mapping summary and its current status."""

    code: str
    label: str
    owner_team: str
    freshness_hours: int
    attempts: int
    score: float
    column: str
    job_id: str
    segment: str
    created_at: int
    status: BatchedMappingSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMappingSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedMappingSummaryStatus) -> bool:
        match self.status:
            case BatchedMappingSummaryStatus.DRAFT:
                match next_:
                    case BatchedMappingSummaryStatus.SUSPENDED | BatchedMappingSummaryStatus.CLOSED:
                        return True
                return False
            case BatchedMappingSummaryStatus.PENDING:
                return next_ == BatchedMappingSummaryStatus.SUSPENDED
            case BatchedMappingSummaryStatus.ACTIVE:
                match next_:
                    case BatchedMappingSummaryStatus.SUSPENDED:
                        return True
                return False
            case BatchedMappingSummaryStatus.SUSPENDED:
                match next_:
                    case BatchedMappingSummaryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedMappingSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched mapping summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(float(self.created_at) - float(self.freshness_hours), 2)

    def copy(self) -> BatchedMappingSummary:
        return BatchedMappingSummary(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            score=self.score,
            column=self.column,
            job_id=self.job_id,
            segment=self.segment,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_mapping_summary(code: str, label: str) -> BatchedMappingSummary:
    """Starts a batched mapping summary in status draft."""
    return BatchedMappingSummary(
        code=code,
        label=label,
        owner_team="",
        freshness_hours=0,
        attempts=0,
        score=0.0,
        column="",
        job_id="",
        segment="",
        created_at=0,
        status=BatchedMappingSummaryStatus.DRAFT,
    )


class BatchedMappingSummaryStore(Protocol):
    """Keeps batched mapping summaries by code."""

    def find(self, code: str) -> BatchedMappingSummary | None: ...

    def save(self, item: BatchedMappingSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedMappingSummary]: ...


@dataclass
class MemoryBatchedMappingSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedMappingSummary]
    order: list[str]

    def find(self, code: str) -> BatchedMappingSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedMappingSummary) -> None:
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

    def list(self) -> list[BatchedMappingSummary]:
        out: list[BatchedMappingSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_mapping_summary_store() -> BatchedMappingSummaryStore:
    return MemoryBatchedMappingSummaryStore(items={}, order=[])


@dataclass
class CachedBatchedMappingSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedMappingSummaryStore
    entries: dict[str, BatchedMappingSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedMappingSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedMappingSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedMappingSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedMappingSummary]:
        return self.inner.list()


def new_cached_batched_mapping_summary_store(
    inner: MemoryBatchedMappingSummaryStore,
    ttl: int,
    clock: Clock,
) -> BatchedMappingSummaryStore:
    return CachedBatchedMappingSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedMappingSummaryQuery:
    """Selects batched mapping summaries. Empty fields match all."""

    owner_team: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedMappingSummary) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedMappingSummary]) -> list[BatchedMappingSummary]:
        matched: list[BatchedMappingSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_mapping_summaries(
    store: BatchedMappingSummaryStore,
    query: BatchedMappingSummaryQuery,
) -> list[BatchedMappingSummary]:
    return query.apply(store.list())


class BatchedMappingSummaryModifier(Protocol):
    """One step of the batched mapping summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMappingSummary, value: float) -> float: ...


@dataclass
class BatchedMappingSummaryAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: BatchedMappingSummary, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class RoundingBatchedMappingSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedMappingSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedMappingSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedMappingSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedMappingSummaryEngine:
    """Runs the batched mapping summary steps in order and keeps a trace of each."""

    steps: list[BatchedMappingSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedMappingSummary) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedMappingSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_mapping_summary_engine() -> BatchedMappingSummaryEngine:
    return BatchedMappingSummaryEngine(
        steps=[BatchedMappingSummaryAttemptsOffsetAdjuster(weight=0.43), RoundingBatchedMappingSummaryAdjuster(step=1.0), MinimumBatchedMappingSummaryAdjuster(minimum=17.2)],
        trace=[],
        floor=2.4,
        ceiling=5643.7,
    )


def batched_mapping_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_mapping_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_batched_mapping_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
