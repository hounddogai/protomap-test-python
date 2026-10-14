"""Lenient audit segments: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.cycle.access_request_bundle import AccessRequestBundle
from acme_data.domains.governance.access_request.cycle.access_request_cycle import (
    normalize_access_request_cycle_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientAuditSegmentStatus(StrEnum):
    """Where a lenient audit segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientAuditSegment:
    """A lenient audit segment. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    owner_id: str
    dataset_id: str
    capacity: int
    version: int
    segment: str
    ends_at: int
    status: LenientAuditSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAuditSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientAuditSegmentStatus) -> bool:
        match self.status:
            case LenientAuditSegmentStatus.OPEN:
                return next_ == LenientAuditSegmentStatus.IN_REVIEW or next_ == LenientAuditSegmentStatus.REOPENED
            case LenientAuditSegmentStatus.IN_REVIEW:
                return next_ == LenientAuditSegmentStatus.RESOLVED
            case LenientAuditSegmentStatus.RESOLVED:
                match next_:
                    case LenientAuditSegmentStatus.REOPENED | LenientAuditSegmentStatus.ARCHIVED:
                        return True
                return False
            case LenientAuditSegmentStatus.REOPENED:
                return next_ == LenientAuditSegmentStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientAuditSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient audit segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_total(self) -> float:
        return round(self.weight * float(self.version), 2)

    def copy(self) -> LenientAuditSegment:
        return LenientAuditSegment(
            code=self.code,
            title=self.title,
            weight=self.weight,
            owner_id=self.owner_id,
            dataset_id=self.dataset_id,
            capacity=self.capacity,
            version=self.version,
            segment=self.segment,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_audit_segment(code: str, title: str) -> LenientAuditSegment:
    """Starts a lenient audit segment in status open."""
    return LenientAuditSegment(
        code=code,
        title=title,
        weight=0.0,
        owner_id="",
        dataset_id="",
        capacity=0,
        version=0,
        segment="",
        ends_at=0,
        status=LenientAuditSegmentStatus.OPEN,
    )


class LenientAuditSegmentStore(Protocol):
    """Keeps lenient audit segments by code."""

    def find(self, code: str) -> LenientAuditSegment | None: ...

    def save(self, item: LenientAuditSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAuditSegment]: ...


@dataclass
class MemoryLenientAuditSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAuditSegment]
    order: list[str]

    def find(self, code: str) -> LenientAuditSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAuditSegment) -> None:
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

    def list(self) -> list[LenientAuditSegment]:
        out: list[LenientAuditSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_audit_segment_store() -> LenientAuditSegmentStore:
    return MemoryLenientAuditSegmentStore(items={}, order=[])


@dataclass
class CachedLenientAuditSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAuditSegmentStore
    entries: dict[str, LenientAuditSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAuditSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAuditSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAuditSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAuditSegment]:
        return self.inner.list()


def new_cached_lenient_audit_segment_store(
    inner: MemoryLenientAuditSegmentStore,
    ttl: int,
    clock: Clock,
) -> LenientAuditSegmentStore:
    return CachedLenientAuditSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAuditSegmentQuery:
    """Selects lenient audit segments. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAuditSegment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAuditSegment]) -> list[LenientAuditSegment]:
        matched: list[LenientAuditSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_audit_segments(
    store: LenientAuditSegmentStore,
    query: LenientAuditSegmentQuery,
) -> list[LenientAuditSegment]:
    return query.apply(store.list())


class LenientAuditSegmentFactor(Protocol):
    """One step of the lenient audit segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAuditSegment, value: float) -> float: ...


@dataclass
class SegmentLenientAuditSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LenientAuditSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientAuditSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAuditSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientAuditSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientAuditSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientAuditSegmentEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LenientAuditSegment, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class LenientAuditSegmentEngine:
    """Runs the lenient audit segment steps in order and keeps a trace of each."""

    steps: list[LenientAuditSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientAuditSegment) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientAuditSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_audit_segment_engine() -> LenientAuditSegmentEngine:
    return LenientAuditSegmentEngine(
        steps=[SegmentLenientAuditSegmentAdjuster(factors={"north": 0.82, "east": 1.13}), PercentLenientAuditSegmentAdjuster(percent=-15.4), CapLenientAuditSegmentAdjuster(cap=44618.0), LenientAuditSegmentEndsAtOffsetAdjuster(weight=1.3)],
        trace=[],
        floor=1.5,
        ceiling=22294.3,
    )


def probe_lenient_audit_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-audit-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_audit_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_access_request_bundles_for_segment(items: list[AccessRequestBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_lenient_audit_segments_from_bundle(items: list[AccessRequestBundle]) -> list[LenientAuditSegment]:
    out: list[LenientAuditSegment] = []
    for item in items:
        derived = new_lenient_audit_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_lenient_audit_segment(item: LenientAuditSegment) -> str:
    return normalize_access_request_cycle_code(item.code)
