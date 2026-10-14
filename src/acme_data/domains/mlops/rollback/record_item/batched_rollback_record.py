"""Batched rollback records: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.assignment.manual_shadow_budget import manual_shadow_budget_weight
from acme_data.domains.mlops.shadow.assignment.primary_shadow_assignment import PrimaryShadowAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedRollbackRecordStatus(StrEnum):
    """Where a batched rollback record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedRollbackRecord:
    """A batched rollback record as the rollback team keeps it."""

    code: str
    title: str
    description: str
    model_id: str
    segment: str
    source: str
    null_ratio: float
    starts_at: int
    threshold: float
    active: bool
    currency: str
    status: BatchedRollbackRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRollbackRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedRollbackRecordStatus) -> bool:
        match self.status:
            case BatchedRollbackRecordStatus.PLANNED:
                match next_:
                    case BatchedRollbackRecordStatus.IN_PROGRESS | BatchedRollbackRecordStatus.CANCELLED:
                        return True
                return False
            case BatchedRollbackRecordStatus.SCHEDULED:
                match next_:
                    case BatchedRollbackRecordStatus.IN_PROGRESS | BatchedRollbackRecordStatus.CANCELLED:
                        return True
                return False
            case BatchedRollbackRecordStatus.IN_PROGRESS:
                return next_ == BatchedRollbackRecordStatus.COMPLETED or next_ == BatchedRollbackRecordStatus.CANCELLED
            case BatchedRollbackRecordStatus.COMPLETED:
                return next_ == BatchedRollbackRecordStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedRollbackRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched rollback record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.starts_at) + self.threshold, 2)

    def copy(self) -> BatchedRollbackRecord:
        return BatchedRollbackRecord(
            code=self.code,
            title=self.title,
            description=self.description,
            model_id=self.model_id,
            segment=self.segment,
            source=self.source,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            threshold=self.threshold,
            active=self.active,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_rollback_record(code: str, title: str) -> BatchedRollbackRecord:
    """Starts a batched rollback record in status planned."""
    return BatchedRollbackRecord(
        code=code,
        title=title,
        description="",
        model_id="",
        segment="",
        source="",
        null_ratio=0.0,
        starts_at=0,
        threshold=0.0,
        active=False,
        currency="",
        status=BatchedRollbackRecordStatus.PLANNED,
    )


class BatchedRollbackRecordStore(Protocol):
    """Keeps batched rollback records by code."""

    def find(self, code: str) -> BatchedRollbackRecord | None: ...

    def save(self, item: BatchedRollbackRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRollbackRecord]: ...


@dataclass
class MemoryBatchedRollbackRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRollbackRecord]
    order: list[str]

    def find(self, code: str) -> BatchedRollbackRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRollbackRecord) -> None:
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

    def list(self) -> list[BatchedRollbackRecord]:
        out: list[BatchedRollbackRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_rollback_record_store() -> BatchedRollbackRecordStore:
    return MemoryBatchedRollbackRecordStore(items={}, order=[])


@dataclass
class CachedBatchedRollbackRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRollbackRecordStore
    entries: dict[str, BatchedRollbackRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRollbackRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRollbackRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRollbackRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRollbackRecord]:
        return self.inner.list()


def new_cached_batched_rollback_record_store(
    inner: MemoryBatchedRollbackRecordStore,
    ttl: int,
    clock: Clock,
) -> BatchedRollbackRecordStore:
    return CachedBatchedRollbackRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRollbackRecordQuery:
    """Selects batched rollback records. Empty fields match all."""

    segment: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRollbackRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRollbackRecord]) -> list[BatchedRollbackRecord]:
        matched: list[BatchedRollbackRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_rollback_records(
    store: BatchedRollbackRecordStore,
    query: BatchedRollbackRecordQuery,
) -> list[BatchedRollbackRecord]:
    return query.apply(store.list())


class BatchedRollbackRecordModifier(Protocol):
    """One step of the batched rollback record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRollbackRecord, value: float) -> float: ...


@dataclass
class CapBatchedRollbackRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedRollbackRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedRollbackRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedRollbackRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentBatchedRollbackRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: BatchedRollbackRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedRollbackRecordThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: BatchedRollbackRecord, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class BatchedRollbackRecordEngine:
    """Runs the batched rollback record steps in order and keeps a trace of each."""

    steps: list[BatchedRollbackRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedRollbackRecord) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedRollbackRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_rollback_record_engine(flags: Registry) -> BatchedRollbackRecordEngine:
    return BatchedRollbackRecordEngine(
        steps=[CapBatchedRollbackRecordAdjuster(cap=12020.0), FlaggedBatchedRollbackRecordAdjuster(flags=flags, flag="batched-rollback-record-manual", percent=-2.8), SegmentBatchedRollbackRecordAdjuster(factors={"west": 1.27}), BatchedRollbackRecordThresholdOffsetAdjuster(weight=1.83)],
        trace=[],
        floor=4.9,
        ceiling=28407.5,
    )


@dataclass
class BatchedRollbackRecordReport:
    """Totals of batched rollback records by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_rollback_record_report(
    title: str,
    items: list[BatchedRollbackRecord],
    clock: Clock,
) -> BatchedRollbackRecordReport:
    groups: dict[str, list[BatchedRollbackRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedRollbackRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return BatchedRollbackRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_rollback_record(score: float) -> str:
    """Names the band a batched rollback record score falls in."""
    if score < 34.7:
        return "watch"
    if score < 63.2:
        return "high"
    if score < 81.1:
        return "low"
    if score < 91.5:
        return "ok"
    return "critical"


def merge_batched_rollback_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_rollback_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_primary_shadow_assignments_for_record(items: list[PrimaryShadowAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_batched_rollback_records_from_assignment(
    items: list[PrimaryShadowAssignment],
) -> list[BatchedRollbackRecord]:
    out: list[BatchedRollbackRecord] = []
    for item in items:
        derived = new_batched_rollback_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_batched_rollback_record(item: BatchedRollbackRecord) -> float:
    return manual_shadow_budget_weight(6, True)
