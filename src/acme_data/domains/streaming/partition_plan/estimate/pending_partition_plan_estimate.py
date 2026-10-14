"""Pending partition plan estimates: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingPartitionPlanEstimateStatus(StrEnum):
    """Where a pending partition plan estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingPartitionPlanEstimate:
    """A pending partition plan estimate as the partition plan team keeps it."""

    code: str
    name: str
    archived: bool
    dataset_id: str
    owner_id: str
    external_ref: str
    ends_at: int
    cost: float
    active: bool
    amount: float
    pinned: bool
    status: PendingPartitionPlanEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPartitionPlanEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingPartitionPlanEstimateStatus) -> bool:
        match self.status:
            case PendingPartitionPlanEstimateStatus.IDLE:
                return next_ == PendingPartitionPlanEstimateStatus.WARMING or next_ == PendingPartitionPlanEstimateStatus.READY
            case PendingPartitionPlanEstimateStatus.WARMING:
                match next_:
                    case PendingPartitionPlanEstimateStatus.READY | PendingPartitionPlanEstimateStatus.STOPPED:
                        return True
                return False
            case PendingPartitionPlanEstimateStatus.READY:
                match next_:
                    case PendingPartitionPlanEstimateStatus.STOPPED:
                        return True
                return False
            case PendingPartitionPlanEstimateStatus.DRAINING:
                return next_ == PendingPartitionPlanEstimateStatus.STOPPED
        return False

    def move_to(self, next_: PendingPartitionPlanEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending partition plan estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'pending partition plan estimate'} {self.code}"

    def net_volume(self) -> float:
        return round(self.cost + float(self.ends_at), 2)

    def copy(self) -> PendingPartitionPlanEstimate:
        return PendingPartitionPlanEstimate(
            code=self.code,
            name=self.name,
            archived=self.archived,
            dataset_id=self.dataset_id,
            owner_id=self.owner_id,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            cost=self.cost,
            active=self.active,
            amount=self.amount,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_partition_plan_estimate(code: str, name: str) -> PendingPartitionPlanEstimate:
    """Starts a pending partition plan estimate in status idle."""
    return PendingPartitionPlanEstimate(
        code=code,
        name=name,
        archived=False,
        dataset_id="",
        owner_id="",
        external_ref="",
        ends_at=0,
        cost=0.0,
        active=False,
        amount=0.0,
        pinned=False,
        status=PendingPartitionPlanEstimateStatus.IDLE,
    )


class PendingPartitionPlanEstimateStore(Protocol):
    """Keeps pending partition plan estimates by code."""

    def find(self, code: str) -> PendingPartitionPlanEstimate | None: ...

    def save(self, item: PendingPartitionPlanEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingPartitionPlanEstimate]: ...


@dataclass
class MemoryPendingPartitionPlanEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingPartitionPlanEstimate]
    order: list[str]

    def find(self, code: str) -> PendingPartitionPlanEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingPartitionPlanEstimate) -> None:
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

    def list(self) -> list[PendingPartitionPlanEstimate]:
        out: list[PendingPartitionPlanEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_partition_plan_estimate_store() -> PendingPartitionPlanEstimateStore:
    return MemoryPendingPartitionPlanEstimateStore(items={}, order=[])


@dataclass
class CachedPendingPartitionPlanEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingPartitionPlanEstimateStore
    entries: dict[str, PendingPartitionPlanEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingPartitionPlanEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingPartitionPlanEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingPartitionPlanEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingPartitionPlanEstimate]:
        return self.inner.list()


def new_cached_pending_partition_plan_estimate_store(
    inner: MemoryPendingPartitionPlanEstimateStore,
    ttl: int,
    clock: Clock,
) -> PendingPartitionPlanEstimateStore:
    return CachedPendingPartitionPlanEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingPartitionPlanEstimateQuery:
    """Selects pending partition plan estimates. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingPartitionPlanEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingPartitionPlanEstimate]) -> list[PendingPartitionPlanEstimate]:
        matched: list[PendingPartitionPlanEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_partition_plan_estimates(
    store: PendingPartitionPlanEstimateStore,
    query: PendingPartitionPlanEstimateQuery,
) -> list[PendingPartitionPlanEstimate]:
    return query.apply(store.list())


@dataclass
class PendingPartitionPlanEstimateReport:
    """Totals of pending partition plan estimates by name."""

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


def build_pending_partition_plan_estimate_report(
    title: str,
    items: list[PendingPartitionPlanEstimate],
    clock: Clock,
) -> PendingPartitionPlanEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return PendingPartitionPlanEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_partition_plan_estimate(score: float) -> str:
    """Names the band a pending partition plan estimate score falls in."""
    if score < 36.7:
        return "low"
    if score < 52.9:
        return "watch"
    if score < 61.0:
        return "minimal"
    if score < 64.2:
        return "critical"
    return "medium"


def pending_partition_plan_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7346.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7346.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_partition_plan_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_partition_plan_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
