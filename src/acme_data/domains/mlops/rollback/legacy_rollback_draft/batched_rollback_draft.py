"""Batched rollback drafts: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.review.fallback_evaluation_rule import (
    normalize_fallback_evaluation_rule_code,
)
from acme_data.domains.mlops.evaluation.review.pending_evaluation_segment import PendingEvaluationSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedRollbackDraftStatus(StrEnum):
    """Where a batched rollback draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedRollbackDraft:
    """A batched rollback draft. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    bytes_scanned: int
    grace_days: int
    source: str
    approved: bool
    status: BatchedRollbackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRollbackDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedRollbackDraftStatus) -> bool:
        match self.status:
            case BatchedRollbackDraftStatus.PROPOSED:
                match next_:
                    case BatchedRollbackDraftStatus.REJECTED | BatchedRollbackDraftStatus.WITHDRAWN:
                        return True
                return False
            case BatchedRollbackDraftStatus.APPROVED:
                match next_:
                    case BatchedRollbackDraftStatus.REJECTED:
                        return True
                return False
            case BatchedRollbackDraftStatus.REJECTED:
                match next_:
                    case BatchedRollbackDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRollbackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched rollback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(float(self.bytes_scanned) * float(self.grace_days), 2)

    def copy(self) -> BatchedRollbackDraft:
        return BatchedRollbackDraft(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            bytes_scanned=self.bytes_scanned,
            grace_days=self.grace_days,
            source=self.source,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_rollback_draft(code: str, name: str) -> BatchedRollbackDraft:
    """Starts a batched rollback draft in status proposed."""
    return BatchedRollbackDraft(
        code=code,
        name=name,
        window_days=0,
        bytes_scanned=0,
        grace_days=0,
        source="",
        approved=False,
        status=BatchedRollbackDraftStatus.PROPOSED,
    )


class BatchedRollbackDraftStore(Protocol):
    """Keeps batched rollback drafts by code."""

    def find(self, code: str) -> BatchedRollbackDraft | None: ...

    def save(self, item: BatchedRollbackDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRollbackDraft]: ...


@dataclass
class MemoryBatchedRollbackDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRollbackDraft]
    order: list[str]

    def find(self, code: str) -> BatchedRollbackDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRollbackDraft) -> None:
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

    def list(self) -> list[BatchedRollbackDraft]:
        out: list[BatchedRollbackDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_rollback_draft_store() -> BatchedRollbackDraftStore:
    return MemoryBatchedRollbackDraftStore(items={}, order=[])


@dataclass
class CachedBatchedRollbackDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRollbackDraftStore
    entries: dict[str, BatchedRollbackDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRollbackDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRollbackDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRollbackDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRollbackDraft]:
        return self.inner.list()


def new_cached_batched_rollback_draft_store(
    inner: MemoryBatchedRollbackDraftStore,
    ttl: int,
    clock: Clock,
) -> BatchedRollbackDraftStore:
    return CachedBatchedRollbackDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRollbackDraftQuery:
    """Selects batched rollback drafts. Empty fields match all."""

    source: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRollbackDraft) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRollbackDraft]) -> list[BatchedRollbackDraft]:
        matched: list[BatchedRollbackDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_rollback_drafts(
    store: BatchedRollbackDraftStore,
    query: BatchedRollbackDraftQuery,
) -> list[BatchedRollbackDraft]:
    return query.apply(store.list())


class BatchedRollbackDraftModifier(Protocol):
    """One step of the batched rollback draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRollbackDraft, value: float) -> float: ...


@dataclass
class CapBatchedRollbackDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedRollbackDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumBatchedRollbackDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedRollbackDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedRollbackDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedRollbackDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedRollbackDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedRollbackDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedRollbackDraftBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: BatchedRollbackDraft, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class FlaggedBatchedRollbackDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedRollbackDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedRollbackDraftEngine:
    """Runs the batched rollback draft steps in order and keeps a trace of each."""

    steps: list[BatchedRollbackDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedRollbackDraft) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedRollbackDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_rollback_draft_engine(flags: Registry) -> BatchedRollbackDraftEngine:
    return BatchedRollbackDraftEngine(
        steps=[CapBatchedRollbackDraftAdjuster(cap=624.0), MinimumBatchedRollbackDraftAdjuster(minimum=12.6), PercentBatchedRollbackDraftAdjuster(percent=13.0), TieredBatchedRollbackDraftAdjuster(bounds=[2394.0, 5674.0, 9292.0, 9365.0], rates=[1.03, 1.09, 1.1, 0.92]), BatchedRollbackDraftBytesScannedOffsetAdjuster(weight=0.62), FlaggedBatchedRollbackDraftAdjuster(flags=flags, flag="batched-rollback-draft-lenient", percent=3.3)],
        trace=[],
        floor=4.5,
        ceiling=50222.5,
    )


def batched_rollback_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_batched_rollback_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-rollback-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_pending_evaluation_segments_for_draft(items: list[PendingEvaluationSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_batched_rollback_drafts_from_segment(
    items: list[PendingEvaluationSegment],
) -> list[BatchedRollbackDraft]:
    out: list[BatchedRollbackDraft] = []
    for item in items:
        derived = new_batched_rollback_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_batched_rollback_draft(item: BatchedRollbackDraft) -> str:
    return normalize_fallback_evaluation_rule_code(item.code)
