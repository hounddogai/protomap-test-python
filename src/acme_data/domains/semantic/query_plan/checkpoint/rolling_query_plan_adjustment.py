"""Rolling query plan adjustments: the record, its stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_slot.batched_dimension_slot import BatchedDimensionSlot
from acme_data.domains.semantic.dimension.dimension_slot.seasonal_dimension_record import (
    seasonal_dimension_record_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingQueryPlanAdjustmentStatus(StrEnum):
    """Where a rolling query plan adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingQueryPlanAdjustment:
    """A rolling query plan adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    checksum: str
    partition: str
    locale: str
    model_id: str
    capacity: int
    external_ref: str
    channel: str
    reviewer: str
    status: RollingQueryPlanAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQueryPlanAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingQueryPlanAdjustmentStatus) -> bool:
        match self.status:
            case RollingQueryPlanAdjustmentStatus.NEW:
                return next_ == RollingQueryPlanAdjustmentStatus.QUEUED
            case RollingQueryPlanAdjustmentStatus.QUEUED:
                match next_:
                    case RollingQueryPlanAdjustmentStatus.RUNNING | RollingQueryPlanAdjustmentStatus.FAILED:
                        return True
                return False
            case RollingQueryPlanAdjustmentStatus.RUNNING:
                match next_:
                    case RollingQueryPlanAdjustmentStatus.DONE:
                        return True
                return False
            case RollingQueryPlanAdjustmentStatus.DONE:
                return next_ == RollingQueryPlanAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: RollingQueryPlanAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling query plan adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> RollingQueryPlanAdjustment:
        return RollingQueryPlanAdjustment(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            partition=self.partition,
            locale=self.locale,
            model_id=self.model_id,
            capacity=self.capacity,
            external_ref=self.external_ref,
            channel=self.channel,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_query_plan_adjustment(code: str, name: str) -> RollingQueryPlanAdjustment:
    """Starts a rolling query plan adjustment in status new."""
    return RollingQueryPlanAdjustment(
        code=code,
        name=name,
        checksum="",
        partition="",
        locale="",
        model_id="",
        capacity=0,
        external_ref="",
        channel="",
        reviewer="",
        status=RollingQueryPlanAdjustmentStatus.NEW,
    )


class RollingQueryPlanAdjustmentStore(Protocol):
    """Keeps rolling query plan adjustments by code."""

    def find(self, code: str) -> RollingQueryPlanAdjustment | None: ...

    def save(self, item: RollingQueryPlanAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingQueryPlanAdjustment]: ...


@dataclass
class MemoryRollingQueryPlanAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingQueryPlanAdjustment]
    order: list[str]

    def find(self, code: str) -> RollingQueryPlanAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingQueryPlanAdjustment) -> None:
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

    def list(self) -> list[RollingQueryPlanAdjustment]:
        out: list[RollingQueryPlanAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_query_plan_adjustment_store() -> RollingQueryPlanAdjustmentStore:
    return MemoryRollingQueryPlanAdjustmentStore(items={}, order=[])


@dataclass
class CachedRollingQueryPlanAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingQueryPlanAdjustmentStore
    entries: dict[str, RollingQueryPlanAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingQueryPlanAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingQueryPlanAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingQueryPlanAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingQueryPlanAdjustment]:
        return self.inner.list()


def new_cached_rolling_query_plan_adjustment_store(
    inner: MemoryRollingQueryPlanAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RollingQueryPlanAdjustmentStore:
    return CachedRollingQueryPlanAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingQueryPlanAdjustmentQuery:
    """Selects rolling query plan adjustments. Empty fields match all."""

    locale: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingQueryPlanAdjustment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingQueryPlanAdjustment]) -> list[RollingQueryPlanAdjustment]:
        matched: list[RollingQueryPlanAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_query_plan_adjustments(
    store: RollingQueryPlanAdjustmentStore,
    query: RollingQueryPlanAdjustmentQuery,
) -> list[RollingQueryPlanAdjustment]:
    return query.apply(store.list())


@dataclass
class RollingQueryPlanAdjustmentView:
    """How screens and exports show a rolling query plan adjustment."""

    code_text: str
    name: str
    checksum_text: str
    partition: str
    locale: str
    model_id: str
    capacity: str
    external_ref: str
    channel: str
    reviewer: str
    status_label: str


def to_rolling_query_plan_adjustment_view(item: RollingQueryPlanAdjustment) -> RollingQueryPlanAdjustmentView:
    return RollingQueryPlanAdjustmentView(
        code_text=item.code,
        name=item.name,
        checksum_text=item.checksum,
        partition=truncate(item.partition, 64),
        locale=item.locale,
        model_id=truncate(item.model_id, 120),
        capacity=str(item.capacity),
        external_ref=item.external_ref,
        channel=item.channel,
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_query_plan_adjustment_views(
    items: list[RollingQueryPlanAdjustment],
) -> list[RollingQueryPlanAdjustmentView]:
    views: list[RollingQueryPlanAdjustmentView] = []
    for item in items:
        views.append(to_rolling_query_plan_adjustment_view(item))
    return views


def sum_rolling_query_plan_adjustment_view(view: RollingQueryPlanAdjustmentView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


def probe_rolling_query_plan_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-query-plan-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_query_plan_adjustment_code(code: str) -> str:
    """Puts a rolling query plan adjustment code in its canonical RQPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQPA-"):
        return clean
    return f"RQPA-{clean.replace(' ', '-')}"


def rolling_query_plan_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55408.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55408.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_dimension_slots_for_adjustment(items: list[BatchedDimensionSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_rolling_query_plan_adjustments_from_slot(
    items: list[BatchedDimensionSlot],
) -> list[RollingQueryPlanAdjustment]:
    out: list[RollingQueryPlanAdjustment] = []
    for item in items:
        derived = new_rolling_query_plan_adjustment(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_rolling_query_plan_adjustment(item: RollingQueryPlanAdjustment) -> str:
    return seasonal_dimension_record_bucket(item.measured_value())
