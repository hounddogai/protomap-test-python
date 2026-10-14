"""Batched join path claims: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.score.dimension_estimate import (
    DimensionEstimate,
    dimension_estimate_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedJoinPathClaimStatus(StrEnum):
    """Where a batched join path claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedJoinPathClaim:
    """The record of a batched join path claim and its current status."""

    code: str
    name: str
    bytes_scanned: int
    created_at: int
    currency: str
    capacity: int
    expires_at: int
    segment: str
    status: BatchedJoinPathClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedJoinPathClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedJoinPathClaimStatus) -> bool:
        match self.status:
            case BatchedJoinPathClaimStatus.NEW:
                return next_ == BatchedJoinPathClaimStatus.FAILED
            case BatchedJoinPathClaimStatus.QUEUED:
                return next_ == BatchedJoinPathClaimStatus.RUNNING or next_ == BatchedJoinPathClaimStatus.DONE
            case BatchedJoinPathClaimStatus.RUNNING:
                return next_ == BatchedJoinPathClaimStatus.FAILED
            case BatchedJoinPathClaimStatus.DONE:
                match next_:
                    case BatchedJoinPathClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedJoinPathClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched join path claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_value(self) -> float:
        return round(float(self.capacity) + float(self.expires_at), 2)

    def copy(self) -> BatchedJoinPathClaim:
        return BatchedJoinPathClaim(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            created_at=self.created_at,
            currency=self.currency,
            capacity=self.capacity,
            expires_at=self.expires_at,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_join_path_claim(code: str, name: str) -> BatchedJoinPathClaim:
    """Starts a batched join path claim in status new."""
    return BatchedJoinPathClaim(
        code=code,
        name=name,
        bytes_scanned=0,
        created_at=0,
        currency="",
        capacity=0,
        expires_at=0,
        segment="",
        status=BatchedJoinPathClaimStatus.NEW,
    )


class BatchedJoinPathClaimStore(Protocol):
    """Keeps batched join path claims by code."""

    def find(self, code: str) -> BatchedJoinPathClaim | None: ...

    def save(self, item: BatchedJoinPathClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedJoinPathClaim]: ...


@dataclass
class MemoryBatchedJoinPathClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedJoinPathClaim]
    order: list[str]

    def find(self, code: str) -> BatchedJoinPathClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedJoinPathClaim) -> None:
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

    def list(self) -> list[BatchedJoinPathClaim]:
        out: list[BatchedJoinPathClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_join_path_claim_store() -> BatchedJoinPathClaimStore:
    return MemoryBatchedJoinPathClaimStore(items={}, order=[])


@dataclass
class CachedBatchedJoinPathClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedJoinPathClaimStore
    entries: dict[str, BatchedJoinPathClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedJoinPathClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedJoinPathClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedJoinPathClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedJoinPathClaim]:
        return self.inner.list()


def new_cached_batched_join_path_claim_store(
    inner: MemoryBatchedJoinPathClaimStore,
    ttl: int,
    clock: Clock,
) -> BatchedJoinPathClaimStore:
    return CachedBatchedJoinPathClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedJoinPathClaimQuery:
    """Selects batched join path claims. Empty fields match all."""

    segment: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedJoinPathClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedJoinPathClaim]) -> list[BatchedJoinPathClaim]:
        matched: list[BatchedJoinPathClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_join_path_claims(
    store: BatchedJoinPathClaimStore,
    query: BatchedJoinPathClaimQuery,
) -> list[BatchedJoinPathClaim]:
    return query.apply(store.list())


class BatchedJoinPathClaimFactor(Protocol):
    """One step of the batched join path claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedJoinPathClaim, value: float) -> float: ...


@dataclass
class SegmentBatchedJoinPathClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: BatchedJoinPathClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedJoinPathClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedJoinPathClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedJoinPathClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedJoinPathClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedJoinPathClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedJoinPathClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedJoinPathClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedJoinPathClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBatchedJoinPathClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedJoinPathClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedJoinPathClaimEngine:
    """Runs the batched join path claim steps in order and keeps a trace of each."""

    steps: list[BatchedJoinPathClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedJoinPathClaim) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[BatchedJoinPathClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_join_path_claim_engine(flags: Registry) -> BatchedJoinPathClaimEngine:
    return BatchedJoinPathClaimEngine(
        steps=[SegmentBatchedJoinPathClaimAdjuster(factors={"online": 1.21, "retail": 0.81}), CapBatchedJoinPathClaimAdjuster(cap=36380.0), PercentBatchedJoinPathClaimAdjuster(percent=9.4), RoundingBatchedJoinPathClaimAdjuster(step=5.0), TieredBatchedJoinPathClaimAdjuster(bounds=[2354.0, 6656.0], rates=[1.01, 0.84]), FlaggedBatchedJoinPathClaimAdjuster(flags=flags, flag="batched-join-path-claim-global", percent=-5.8)],
        trace=[],
        floor=3.9,
        ceiling=80919.5,
    )


@dataclass
class BatchedJoinPathClaimView:
    """How screens and exports show a batched join path claim."""

    code: str
    name: str
    bytes_scanned: str
    created_at: str
    currency_text: str
    capacity: str
    expires_at: str
    segment: str
    status_label: str


def to_batched_join_path_claim_view(item: BatchedJoinPathClaim) -> BatchedJoinPathClaimView:
    return BatchedJoinPathClaimView(
        code=item.code,
        name=item.name,
        bytes_scanned=str(item.bytes_scanned),
        created_at=str(item.created_at),
        currency_text=truncate(item.currency, 40),
        capacity=str(item.capacity),
        expires_at=str(item.expires_at),
        segment=truncate(item.segment, 120),
        status_label=f"{item.status}".upper(),
    )


def to_batched_join_path_claim_views(items: list[BatchedJoinPathClaim]) -> list[BatchedJoinPathClaimView]:
    views: list[BatchedJoinPathClaimView] = []
    for item in items:
        views.append(to_batched_join_path_claim_view(item))
    return views


def sum_batched_join_path_claim_view(view: BatchedJoinPathClaimView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_created_at = int(view.created_at)
    parsed_capacity = int(view.capacity)
    return float(parsed_bytes_scanned) + float(parsed_created_at) + float(parsed_capacity)


def batched_join_path_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_batched_join_path_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-join-path-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_batched_join_path_claim_code(code: str) -> str:
    """Puts a batched join path claim code in its canonical BJPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BJPC-"):
        return clean
    return f"BJPC-{clean.replace(' ', '-')}"


def summarize_dimension_estimates_for_claim(items: list[DimensionEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_join_path_claims_from_estimate(items: list[DimensionEstimate]) -> list[BatchedJoinPathClaim]:
    out: list[BatchedJoinPathClaim] = []
    for item in items:
        derived = new_batched_join_path_claim(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_batched_join_path_claim(item: BatchedJoinPathClaim) -> float:
    return dimension_estimate_weight(9, True)
