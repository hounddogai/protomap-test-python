"""Batched mapping snapshots: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.throttle_override.global_throttle_score import GlobalThrottleScore
from acme_data.domains.ingestion.throttle.throttle_override.lenient_throttle_group import (
    normalize_lenient_throttle_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedMappingSnapshotStatus(StrEnum):
    """Where a batched mapping snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedMappingSnapshot:
    """The record of a batched mapping snapshot and its current status."""

    code: str
    label: str
    limit: int
    approved: bool
    tags: list[str]
    ends_at: int
    priority: int
    segment: str
    country: str
    external_ref: str
    status: BatchedMappingSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMappingSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedMappingSnapshotStatus) -> bool:
        match self.status:
            case BatchedMappingSnapshotStatus.NEW:
                match next_:
                    case BatchedMappingSnapshotStatus.RUNNING | BatchedMappingSnapshotStatus.FAILED:
                        return True
                return False
            case BatchedMappingSnapshotStatus.QUEUED:
                match next_:
                    case BatchedMappingSnapshotStatus.FAILED:
                        return True
                return False
            case BatchedMappingSnapshotStatus.RUNNING:
                return next_ == BatchedMappingSnapshotStatus.DONE or next_ == BatchedMappingSnapshotStatus.FAILED
            case BatchedMappingSnapshotStatus.DONE:
                return next_ == BatchedMappingSnapshotStatus.FAILED
        return False

    def move_to(self, next_: BatchedMappingSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched mapping snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.priority) * float(self.ends_at), 2)

    def copy(self) -> BatchedMappingSnapshot:
        return BatchedMappingSnapshot(
            code=self.code,
            label=self.label,
            limit=self.limit,
            approved=self.approved,
            tags=self.tags,
            ends_at=self.ends_at,
            priority=self.priority,
            segment=self.segment,
            country=self.country,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_mapping_snapshot(code: str, label: str) -> BatchedMappingSnapshot:
    """Starts a batched mapping snapshot in status new."""
    return BatchedMappingSnapshot(
        code=code,
        label=label,
        limit=0,
        approved=False,
        tags=[],
        ends_at=0,
        priority=0,
        segment="",
        country="",
        external_ref="",
        status=BatchedMappingSnapshotStatus.NEW,
    )


class BatchedMappingSnapshotRule(Protocol):
    """A rule a batched mapping snapshot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMappingSnapshot) -> list[str]: ...


@dataclass
class BatchedMappingSnapshotRequiredCountryRule:
    message: str

    def check(self, item: BatchedMappingSnapshot) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMappingSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: BatchedMappingSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMappingSnapshotSegmentLengthRule:
    max_length: int

    def check(self, item: BatchedMappingSnapshot) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMappingSnapshotRequiredSegmentRule:
    message: str

    def check(self, item: BatchedMappingSnapshot) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMappingSnapshotCodeLengthRule:
    max_length: int

    def check(self, item: BatchedMappingSnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMappingSnapshotRequiredLabelRule:
    message: str

    def check(self, item: BatchedMappingSnapshot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMappingSnapshotValidator:
    """Runs every rule of a batched mapping snapshot."""

    rules: list[BatchedMappingSnapshotRule]

    def validate(self, item: BatchedMappingSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedMappingSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMappingSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_mapping_snapshot_validator() -> BatchedMappingSnapshotValidator:
    return BatchedMappingSnapshotValidator(
        rules=[BatchedMappingSnapshotRequiredCountryRule(message="batched mapping snapshot needs this field"), BatchedMappingSnapshotLabelLengthRule(max_length=86400), BatchedMappingSnapshotSegmentLengthRule(max_length=255), BatchedMappingSnapshotRequiredSegmentRule(message="batched mapping snapshot needs an entry"), BatchedMappingSnapshotCodeLengthRule(max_length=1000), BatchedMappingSnapshotRequiredLabelRule(message="batched mapping snapshot needs an entry")],
    )


class BatchedMappingSnapshotStore(Protocol):
    """Keeps batched mapping snapshots by code."""

    def find(self, code: str) -> BatchedMappingSnapshot | None: ...

    def save(self, item: BatchedMappingSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedMappingSnapshot]: ...


@dataclass
class MemoryBatchedMappingSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedMappingSnapshot]
    order: list[str]

    def find(self, code: str) -> BatchedMappingSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedMappingSnapshot) -> None:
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

    def list(self) -> list[BatchedMappingSnapshot]:
        out: list[BatchedMappingSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_mapping_snapshot_store() -> BatchedMappingSnapshotStore:
    return MemoryBatchedMappingSnapshotStore(items={}, order=[])


@dataclass
class CachedBatchedMappingSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedMappingSnapshotStore
    entries: dict[str, BatchedMappingSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedMappingSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedMappingSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedMappingSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedMappingSnapshot]:
        return self.inner.list()


def new_cached_batched_mapping_snapshot_store(
    inner: MemoryBatchedMappingSnapshotStore,
    ttl: int,
    clock: Clock,
) -> BatchedMappingSnapshotStore:
    return CachedBatchedMappingSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedMappingSnapshotQuery:
    """Selects batched mapping snapshots. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedMappingSnapshot) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedMappingSnapshot]) -> list[BatchedMappingSnapshot]:
        matched: list[BatchedMappingSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_mapping_snapshots(
    store: BatchedMappingSnapshotStore,
    query: BatchedMappingSnapshotQuery,
) -> list[BatchedMappingSnapshot]:
    return query.apply(store.list())


class BatchedMappingSnapshotModifier(Protocol):
    """One step of the batched mapping snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMappingSnapshot, value: float) -> float: ...


@dataclass
class MinimumBatchedMappingSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedMappingSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBatchedMappingSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedMappingSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentBatchedMappingSnapshotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedMappingSnapshot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedMappingSnapshotEngine:
    """Runs the batched mapping snapshot steps in order and keeps a trace of each."""

    steps: list[BatchedMappingSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedMappingSnapshot) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedMappingSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_mapping_snapshot_engine() -> BatchedMappingSnapshotEngine:
    return BatchedMappingSnapshotEngine(
        steps=[MinimumBatchedMappingSnapshotAdjuster(minimum=47.7), TieredBatchedMappingSnapshotAdjuster(bounds=[123.0, 1816.0, 6551.0], rates=[0.86, 1.13, 1.02]), PercentBatchedMappingSnapshotAdjuster(percent=-4.8)],
        trace=[],
        floor=1.8,
        ceiling=73833.3,
    )


def merge_batched_mapping_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_mapping_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def batched_mapping_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_batched_mapping_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-mapping-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_throttle_scores_for_snapshot(items: list[GlobalThrottleScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_batched_mapping_snapshots_from_score(items: list[GlobalThrottleScore]) -> list[BatchedMappingSnapshot]:
    out: list[BatchedMappingSnapshot] = []
    for item in items:
        derived = new_batched_mapping_snapshot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_batched_mapping_snapshot(item: BatchedMappingSnapshot) -> str:
    return normalize_lenient_throttle_group_code(item.code)
