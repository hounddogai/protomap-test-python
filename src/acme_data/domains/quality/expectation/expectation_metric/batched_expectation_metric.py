"""Batched expectation metrics: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedExpectationMetricStatus(StrEnum):
    """Where a batched expectation metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedExpectationMetric:
    """One batched expectation metric, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    checksum: str
    sequence: int
    drift: float
    pinned: bool
    quantity: int
    created_at: int
    archived: bool
    status: BatchedExpectationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExpectationMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedExpectationMetricStatus) -> bool:
        match self.status:
            case BatchedExpectationMetricStatus.PROPOSED:
                return next_ == BatchedExpectationMetricStatus.REJECTED
            case BatchedExpectationMetricStatus.APPROVED:
                match next_:
                    case BatchedExpectationMetricStatus.REJECTED | BatchedExpectationMetricStatus.WITHDRAWN:
                        return True
                return False
            case BatchedExpectationMetricStatus.REJECTED:
                return next_ == BatchedExpectationMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedExpectationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched expectation metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.quantity) - float(self.duration_minutes), 2)

    def copy(self) -> BatchedExpectationMetric:
        return BatchedExpectationMetric(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            sequence=self.sequence,
            drift=self.drift,
            pinned=self.pinned,
            quantity=self.quantity,
            created_at=self.created_at,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_expectation_metric(code: str, title: str) -> BatchedExpectationMetric:
    """Starts a batched expectation metric in status proposed."""
    return BatchedExpectationMetric(
        code=code,
        title=title,
        duration_minutes=0,
        checksum="",
        sequence=0,
        drift=0.0,
        pinned=False,
        quantity=0,
        created_at=0,
        archived=False,
        status=BatchedExpectationMetricStatus.PROPOSED,
    )


class BatchedExpectationMetricStore(Protocol):
    """Keeps batched expectation metrics by code."""

    def find(self, code: str) -> BatchedExpectationMetric | None: ...

    def save(self, item: BatchedExpectationMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExpectationMetric]: ...


@dataclass
class MemoryBatchedExpectationMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExpectationMetric]
    order: list[str]

    def find(self, code: str) -> BatchedExpectationMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExpectationMetric) -> None:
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

    def list(self) -> list[BatchedExpectationMetric]:
        out: list[BatchedExpectationMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_expectation_metric_store() -> BatchedExpectationMetricStore:
    return MemoryBatchedExpectationMetricStore(items={}, order=[])


@dataclass
class CachedBatchedExpectationMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExpectationMetricStore
    entries: dict[str, BatchedExpectationMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExpectationMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExpectationMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExpectationMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExpectationMetric]:
        return self.inner.list()


def new_cached_batched_expectation_metric_store(
    inner: MemoryBatchedExpectationMetricStore,
    ttl: int,
    clock: Clock,
) -> BatchedExpectationMetricStore:
    return CachedBatchedExpectationMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExpectationMetricQuery:
    """Selects batched expectation metrics. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExpectationMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExpectationMetric]) -> list[BatchedExpectationMetric]:
        matched: list[BatchedExpectationMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_expectation_metrics(
    store: BatchedExpectationMetricStore,
    query: BatchedExpectationMetricQuery,
) -> list[BatchedExpectationMetric]:
    return query.apply(store.list())


@dataclass
class BatchedExpectationMetricReport:
    """Totals of batched expectation metrics by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_batched_expectation_metric_report(
    title: str,
    items: list[BatchedExpectationMetric],
    clock: Clock,
) -> BatchedExpectationMetricReport:
    groups: dict[str, list[BatchedExpectationMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedExpectationMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return BatchedExpectationMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_batched_expectation_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-expectation-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_expectation_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_batched_expectation_metric(score: float) -> str:
    """Names the band a batched expectation metric score falls in."""
    if score < 39.6:
        return "low"
    if score < 65.4:
        return "minimal"
    if score < 70.5:
        return "critical"
    if score < 96.0:
        return "high"
    return "watch"


def batched_expectation_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
