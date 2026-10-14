"""Batched exposure schedules: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.metric_tier.metric_schedule import MetricSchedule
from acme_data.domains.experimentation.metric.metric_tier.seasonal_metric_tier import seasonal_metric_tier_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedExposureScheduleStatus(StrEnum):
    """Where a batched exposure schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedExposureSchedule:
    """A batched exposure schedule as the exposure team keeps it."""

    code: str
    label: str
    column: str
    pinned: bool
    category: str
    timezone: str
    country: str
    cost: float
    starts_at: int
    currency: str
    status: BatchedExposureScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExposureScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedExposureScheduleStatus) -> bool:
        match self.status:
            case BatchedExposureScheduleStatus.PROPOSED:
                match next_:
                    case BatchedExposureScheduleStatus.REJECTED | BatchedExposureScheduleStatus.WITHDRAWN:
                        return True
                return False
            case BatchedExposureScheduleStatus.APPROVED:
                match next_:
                    case BatchedExposureScheduleStatus.REJECTED | BatchedExposureScheduleStatus.WITHDRAWN:
                        return True
                return False
            case BatchedExposureScheduleStatus.REJECTED:
                match next_:
                    case BatchedExposureScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedExposureScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched exposure schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(self.cost - float(self.starts_at), 2)

    def copy(self) -> BatchedExposureSchedule:
        return BatchedExposureSchedule(
            code=self.code,
            label=self.label,
            column=self.column,
            pinned=self.pinned,
            category=self.category,
            timezone=self.timezone,
            country=self.country,
            cost=self.cost,
            starts_at=self.starts_at,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_batched_exposure_schedule(code: str, label: str) -> BatchedExposureSchedule:
    """Starts a batched exposure schedule in status proposed."""
    return BatchedExposureSchedule(
        code=code,
        label=label,
        column="",
        pinned=False,
        category="",
        timezone="",
        country="",
        cost=0.0,
        starts_at=0,
        currency="",
        status=BatchedExposureScheduleStatus.PROPOSED,
    )


class BatchedExposureScheduleStore(Protocol):
    """Keeps batched exposure schedules by code."""

    def find(self, code: str) -> BatchedExposureSchedule | None: ...

    def save(self, item: BatchedExposureSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExposureSchedule]: ...


@dataclass
class MemoryBatchedExposureScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExposureSchedule]
    order: list[str]

    def find(self, code: str) -> BatchedExposureSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExposureSchedule) -> None:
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

    def list(self) -> list[BatchedExposureSchedule]:
        out: list[BatchedExposureSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_exposure_schedule_store() -> BatchedExposureScheduleStore:
    return MemoryBatchedExposureScheduleStore(items={}, order=[])


@dataclass
class CachedBatchedExposureScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExposureScheduleStore
    entries: dict[str, BatchedExposureSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExposureSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExposureSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExposureSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExposureSchedule]:
        return self.inner.list()


def new_cached_batched_exposure_schedule_store(
    inner: MemoryBatchedExposureScheduleStore,
    ttl: int,
    clock: Clock,
) -> BatchedExposureScheduleStore:
    return CachedBatchedExposureScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExposureScheduleQuery:
    """Selects batched exposure schedules. Empty fields match all."""

    category: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExposureSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExposureSchedule]) -> list[BatchedExposureSchedule]:
        matched: list[BatchedExposureSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_exposure_schedules(
    store: BatchedExposureScheduleStore,
    query: BatchedExposureScheduleQuery,
) -> list[BatchedExposureSchedule]:
    return query.apply(store.list())


class BatchedExposureScheduleModifier(Protocol):
    """One step of the batched exposure schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExposureSchedule, value: float) -> float: ...


@dataclass
class TieredBatchedExposureScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedExposureSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryBatchedExposureScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: BatchedExposureSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedBatchedExposureScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedExposureSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedExposureScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedExposureSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapBatchedExposureScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedExposureSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentBatchedExposureScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedExposureSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedExposureScheduleEngine:
    """Runs the batched exposure schedule steps in order and keeps a trace of each."""

    steps: list[BatchedExposureScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedExposureSchedule) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[BatchedExposureSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_exposure_schedule_engine(flags: Registry) -> BatchedExposureScheduleEngine:
    return BatchedExposureScheduleEngine(
        steps=[TieredBatchedExposureScheduleAdjuster(bounds=[4739.0, 6633.0, 6663.0], rates=[0.91, 1.16, 0.81]), CategoryBatchedExposureScheduleAdjuster(factors={"north": 1.34}), FlaggedBatchedExposureScheduleAdjuster(flags=flags, flag="batched-exposure-schedule-weighted", percent=-0.1), RoundingBatchedExposureScheduleAdjuster(step=0.05), CapBatchedExposureScheduleAdjuster(cap=44959.0), PercentBatchedExposureScheduleAdjuster(percent=20.0)],
        trace=[],
        floor=4.8,
        ceiling=24289.0,
    )


@dataclass
class BatchedExposureScheduleView:
    """How screens and exports show a batched exposure schedule."""

    code_text: str
    label_text: str
    column: str
    pinned: str
    category: str
    timezone: str
    country: str
    cost: str
    starts_at: str
    currency_text: str
    status_label: str


def to_batched_exposure_schedule_view(item: BatchedExposureSchedule) -> BatchedExposureScheduleView:
    return BatchedExposureScheduleView(
        code_text=item.code,
        label_text=item.label,
        column=truncate(item.column, 120),
        pinned=f"{item.pinned}",
        category=item.category,
        timezone=truncate(item.timezone, 64),
        country=truncate(item.country, 80),
        cost=format(item.cost, ".2f"),
        starts_at=str(item.starts_at),
        currency_text=truncate(item.currency, 40),
        status_label=f"{item.status}".upper(),
    )


def to_batched_exposure_schedule_views(items: list[BatchedExposureSchedule]) -> list[BatchedExposureScheduleView]:
    views: list[BatchedExposureScheduleView] = []
    for item in items:
        views.append(to_batched_exposure_schedule_view(item))
    return views


def sum_batched_exposure_schedule_view(view: BatchedExposureScheduleView) -> float:
    parsed_cost = float(view.cost)
    parsed_starts_at = int(view.starts_at)
    return parsed_cost + float(parsed_starts_at)


def probe_batched_exposure_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-exposure-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_exposure_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def batched_exposure_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28699.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28699.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_metric_schedules_for_schedule(items: list[MetricSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_batched_exposure_schedules_from_schedule(items: list[MetricSchedule]) -> list[BatchedExposureSchedule]:
    out: list[BatchedExposureSchedule] = []
    for item in items:
        derived = new_batched_exposure_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_batched_exposure_schedule(item: BatchedExposureSchedule) -> str:
    return seasonal_metric_tier_bucket(item.weighted_value())
