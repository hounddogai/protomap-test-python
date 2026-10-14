"""Batched backfill quotas: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.template.primary_cursor_mapping import (
    PrimaryCursorMapping,
    classify_primary_cursor_mapping,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedBackfillQuotaStatus(StrEnum):
    """Where a batched backfill quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedBackfillQuota:
    """A batched backfill quota. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    priority: int
    feature_name: str
    margin: float
    checksum: str
    status: BatchedBackfillQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedBackfillQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedBackfillQuotaStatus) -> bool:
        match self.status:
            case BatchedBackfillQuotaStatus.NEW:
                return next_ == BatchedBackfillQuotaStatus.RUNNING
            case BatchedBackfillQuotaStatus.QUEUED:
                return next_ == BatchedBackfillQuotaStatus.RUNNING
            case BatchedBackfillQuotaStatus.RUNNING:
                match next_:
                    case BatchedBackfillQuotaStatus.DONE | BatchedBackfillQuotaStatus.FAILED:
                        return True
                return False
            case BatchedBackfillQuotaStatus.DONE:
                match next_:
                    case BatchedBackfillQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedBackfillQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched backfill quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched backfill quota'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.priority) - self.margin, 2)

    def copy(self) -> BatchedBackfillQuota:
        return BatchedBackfillQuota(
            code=self.code,
            name=self.name,
            limit=self.limit,
            priority=self.priority,
            feature_name=self.feature_name,
            margin=self.margin,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_backfill_quota(code: str, name: str) -> BatchedBackfillQuota:
    """Starts a batched backfill quota in status new."""
    return BatchedBackfillQuota(
        code=code,
        name=name,
        limit=0,
        priority=0,
        feature_name="",
        margin=0.0,
        checksum="",
        status=BatchedBackfillQuotaStatus.NEW,
    )


class BatchedBackfillQuotaStore(Protocol):
    """Keeps batched backfill quotas by code."""

    def find(self, code: str) -> BatchedBackfillQuota | None: ...

    def save(self, item: BatchedBackfillQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedBackfillQuota]: ...


@dataclass
class MemoryBatchedBackfillQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedBackfillQuota]
    order: list[str]

    def find(self, code: str) -> BatchedBackfillQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedBackfillQuota) -> None:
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

    def list(self) -> list[BatchedBackfillQuota]:
        out: list[BatchedBackfillQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_backfill_quota_store() -> BatchedBackfillQuotaStore:
    return MemoryBatchedBackfillQuotaStore(items={}, order=[])


@dataclass
class CachedBatchedBackfillQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedBackfillQuotaStore
    entries: dict[str, BatchedBackfillQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedBackfillQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedBackfillQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedBackfillQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedBackfillQuota]:
        return self.inner.list()


def new_cached_batched_backfill_quota_store(
    inner: MemoryBatchedBackfillQuotaStore,
    ttl: int,
    clock: Clock,
) -> BatchedBackfillQuotaStore:
    return CachedBatchedBackfillQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedBackfillQuotaQuery:
    """Selects batched backfill quotas. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedBackfillQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedBackfillQuota]) -> list[BatchedBackfillQuota]:
        matched: list[BatchedBackfillQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_backfill_quotas(
    store: BatchedBackfillQuotaStore,
    query: BatchedBackfillQuotaQuery,
) -> list[BatchedBackfillQuota]:
    return query.apply(store.list())


class BatchedBackfillQuotaModifier(Protocol):
    """One step of the batched backfill quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedBackfillQuota, value: float) -> float: ...


@dataclass
class BatchedBackfillQuotaLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: BatchedBackfillQuota, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class MinimumBatchedBackfillQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedBackfillQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBatchedBackfillQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedBackfillQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBatchedBackfillQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedBackfillQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingBatchedBackfillQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedBackfillQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedBackfillQuotaEngine:
    """Runs the batched backfill quota steps in order and keeps a trace of each."""

    steps: list[BatchedBackfillQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedBackfillQuota) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedBackfillQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_backfill_quota_engine(flags: Registry) -> BatchedBackfillQuotaEngine:
    return BatchedBackfillQuotaEngine(
        steps=[BatchedBackfillQuotaLimitOffsetAdjuster(weight=1.82), MinimumBatchedBackfillQuotaAdjuster(minimum=25.7), FlaggedBatchedBackfillQuotaAdjuster(flags=flags, flag="batched-backfill-quota-fallback", percent=8.1), NameBatchedBackfillQuotaAdjuster(factors={"south": 0.94}), RoundingBatchedBackfillQuotaAdjuster(step=0.25)],
        trace=[],
        floor=0.3,
        ceiling=77548.4,
    )


@dataclass
class BatchedBackfillQuotaReport:
    """Totals of batched backfill quotas by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_batched_backfill_quota_report(
    title: str,
    items: list[BatchedBackfillQuota],
    clock: Clock,
) -> BatchedBackfillQuotaReport:
    groups: dict[str, list[BatchedBackfillQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedBackfillQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return BatchedBackfillQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_backfill_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63351.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63351.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_backfill_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_batched_backfill_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-backfill-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_backfill_quota(score: float) -> str:
    """Names the band a batched backfill quota score falls in."""
    if score < 36.5:
        return "ok"
    if score < 51.0:
        return "critical"
    if score < 63.1:
        return "medium"
    if score < 99.7:
        return "minimal"
    return "high"


def summarize_primary_cursor_mappings_for_quota(items: list[PrimaryCursorMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_batched_backfill_quotas_from_mapping(items: list[PrimaryCursorMapping]) -> list[BatchedBackfillQuota]:
    out: list[BatchedBackfillQuota] = []
    for item in items:
        derived = new_batched_backfill_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_batched_backfill_quota(item: BatchedBackfillQuota) -> str:
    return classify_primary_cursor_mapping(item.effective_value())
