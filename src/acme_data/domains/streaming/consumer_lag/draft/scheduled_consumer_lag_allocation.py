"""Scheduled consumer lag allocations: the record, its stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.review.topic_estimate import TopicEstimate
from acme_data.domains.streaming.topic.review.topic_review import normalize_topic_review_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledConsumerLagAllocationStatus(StrEnum):
    """Where a scheduled consumer lag allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledConsumerLagAllocation:
    """The record of a scheduled consumer lag allocation and its current status."""

    code: str
    title: str
    created_at: int
    summary: str
    ceiling: float
    visible: bool
    name: str
    attempts: int
    discount: float
    status: ScheduledConsumerLagAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledConsumerLagAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledConsumerLagAllocationStatus) -> bool:
        match self.status:
            case ScheduledConsumerLagAllocationStatus.REQUESTED:
                match next_:
                    case ScheduledConsumerLagAllocationStatus.REVOKED | ScheduledConsumerLagAllocationStatus.EXPIRED:
                        return True
                return False
            case ScheduledConsumerLagAllocationStatus.GRANTED:
                match next_:
                    case ScheduledConsumerLagAllocationStatus.EXPIRED:
                        return True
                return False
            case ScheduledConsumerLagAllocationStatus.REVOKED:
                return next_ == ScheduledConsumerLagAllocationStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledConsumerLagAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled consumer lag allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled consumer lag allocation'} {self.code}"

    def net_value(self) -> float:
        return round(self.ceiling + self.discount, 2)

    def copy(self) -> ScheduledConsumerLagAllocation:
        return ScheduledConsumerLagAllocation(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            summary=self.summary,
            ceiling=self.ceiling,
            visible=self.visible,
            name=self.name,
            attempts=self.attempts,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_consumer_lag_allocation(code: str, title: str) -> ScheduledConsumerLagAllocation:
    """Starts a scheduled consumer lag allocation in status requested."""
    return ScheduledConsumerLagAllocation(
        code=code,
        title=title,
        created_at=0,
        summary="",
        ceiling=0.0,
        visible=False,
        name="",
        attempts=0,
        discount=0.0,
        status=ScheduledConsumerLagAllocationStatus.REQUESTED,
    )


class ScheduledConsumerLagAllocationStore(Protocol):
    """Keeps scheduled consumer lag allocations by code."""

    def find(self, code: str) -> ScheduledConsumerLagAllocation | None: ...

    def save(self, item: ScheduledConsumerLagAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledConsumerLagAllocation]: ...


@dataclass
class MemoryScheduledConsumerLagAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledConsumerLagAllocation]
    order: list[str]

    def find(self, code: str) -> ScheduledConsumerLagAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledConsumerLagAllocation) -> None:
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

    def list(self) -> list[ScheduledConsumerLagAllocation]:
        out: list[ScheduledConsumerLagAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_consumer_lag_allocation_store() -> ScheduledConsumerLagAllocationStore:
    return MemoryScheduledConsumerLagAllocationStore(items={}, order=[])


@dataclass
class CachedScheduledConsumerLagAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledConsumerLagAllocationStore
    entries: dict[str, ScheduledConsumerLagAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledConsumerLagAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledConsumerLagAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledConsumerLagAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledConsumerLagAllocation]:
        return self.inner.list()


def new_cached_scheduled_consumer_lag_allocation_store(
    inner: MemoryScheduledConsumerLagAllocationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledConsumerLagAllocationStore:
    return CachedScheduledConsumerLagAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledConsumerLagAllocationQuery:
    """Selects scheduled consumer lag allocations. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledConsumerLagAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledConsumerLagAllocation]) -> list[ScheduledConsumerLagAllocation]:
        matched: list[ScheduledConsumerLagAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_consumer_lag_allocations(
    store: ScheduledConsumerLagAllocationStore,
    query: ScheduledConsumerLagAllocationQuery,
) -> list[ScheduledConsumerLagAllocation]:
    return query.apply(store.list())


class ScheduledConsumerLagAllocationFactor(Protocol):
    """One step of the scheduled consumer lag allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledConsumerLagAllocation, value: float) -> float: ...


@dataclass
class CapScheduledConsumerLagAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledConsumerLagAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledConsumerLagAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledConsumerLagAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledConsumerLagAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledConsumerLagAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledConsumerLagAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledConsumerLagAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledConsumerLagAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledConsumerLagAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledConsumerLagAllocationAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ScheduledConsumerLagAllocation, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class ScheduledConsumerLagAllocationEngine:
    """Runs the scheduled consumer lag allocation steps in order and keeps a trace of each."""

    steps: list[ScheduledConsumerLagAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledConsumerLagAllocation) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledConsumerLagAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_consumer_lag_allocation_engine() -> ScheduledConsumerLagAllocationEngine:
    return ScheduledConsumerLagAllocationEngine(
        steps=[CapScheduledConsumerLagAllocationAdjuster(cap=30304.0), RoundingScheduledConsumerLagAllocationAdjuster(step=0.1), TieredScheduledConsumerLagAllocationAdjuster(bounds=[2783.0, 7398.0, 9321.0], rates=[0.98, 1.1, 1.2]), PercentScheduledConsumerLagAllocationAdjuster(percent=-15.5), MinimumScheduledConsumerLagAllocationAdjuster(minimum=30.8), ScheduledConsumerLagAllocationAttemptsOffsetAdjuster(weight=0.09)],
        trace=[],
        floor=2.0,
        ceiling=55804.5,
    )


@dataclass
class ScheduledConsumerLagAllocationView:
    """How screens and exports show a scheduled consumer lag allocation."""

    code: str
    title: str
    created_at: str
    summary: str
    ceiling: str
    visible_text: str
    name: str
    attempts: str
    discount: str
    status_label: str


def to_scheduled_consumer_lag_allocation_view(
    item: ScheduledConsumerLagAllocation,
) -> ScheduledConsumerLagAllocationView:
    return ScheduledConsumerLagAllocationView(
        code=item.code,
        title=item.title,
        created_at=str(item.created_at),
        summary=item.summary,
        ceiling=format(item.ceiling, ".2f"),
        visible_text=f"{item.visible}",
        name=item.name,
        attempts=str(item.attempts),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_consumer_lag_allocation_views(
    items: list[ScheduledConsumerLagAllocation],
) -> list[ScheduledConsumerLagAllocationView]:
    views: list[ScheduledConsumerLagAllocationView] = []
    for item in items:
        views.append(to_scheduled_consumer_lag_allocation_view(item))
    return views


def sum_scheduled_consumer_lag_allocation_view(view: ScheduledConsumerLagAllocationView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_ceiling = float(view.ceiling)
    parsed_attempts = int(view.attempts)
    return float(parsed_created_at) + parsed_ceiling + float(parsed_attempts)


def normalize_scheduled_consumer_lag_allocation_code(code: str) -> str:
    """Puts a scheduled consumer lag allocation code in its canonical SCLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCLA-"):
        return clean
    return f"SCLA-{clean.replace(' ', '-')}"


def scheduled_consumer_lag_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_scheduled_consumer_lag_allocation(score: float) -> str:
    """Names the band a scheduled consumer lag allocation score falls in."""
    if score < 4.1:
        return "low"
    if score < 60.3:
        return "watch"
    return "ok"


def summarize_topic_estimates_for_allocation(items: list[TopicEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_scheduled_consumer_lag_allocations_from_estimate(
    items: list[TopicEstimate],
) -> list[ScheduledConsumerLagAllocation]:
    out: list[ScheduledConsumerLagAllocation] = []
    for item in items:
        derived = new_scheduled_consumer_lag_allocation(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_scheduled_consumer_lag_allocation(item: ScheduledConsumerLagAllocation) -> str:
    return normalize_topic_review_code(item.code)
