"""Scheduled query plan segments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledQueryPlanSegmentStatus(StrEnum):
    """Where a scheduled query plan segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ScheduledQueryPlanSegment:
    """The record of a scheduled query plan segment and its current status."""

    code: str
    label: str
    pinned: bool
    rate: float
    timezone: str
    window_days: int
    retries: int
    attributes: dict[str, str]
    external_ref: str
    starts_at: int
    title: str
    status: ScheduledQueryPlanSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryPlanSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryPlanSegmentStatus) -> bool:
        match self.status:
            case ScheduledQueryPlanSegmentStatus.IDLE:
                match next_:
                    case ScheduledQueryPlanSegmentStatus.WARMING | ScheduledQueryPlanSegmentStatus.STOPPED:
                        return True
                return False
            case ScheduledQueryPlanSegmentStatus.WARMING:
                match next_:
                    case ScheduledQueryPlanSegmentStatus.DRAINING:
                        return True
                return False
            case ScheduledQueryPlanSegmentStatus.READY:
                match next_:
                    case ScheduledQueryPlanSegmentStatus.DRAINING | ScheduledQueryPlanSegmentStatus.STOPPED:
                        return True
                return False
            case ScheduledQueryPlanSegmentStatus.DRAINING:
                match next_:
                    case ScheduledQueryPlanSegmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQueryPlanSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query plan segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.retries) - float(self.starts_at), 2)

    def copy(self) -> ScheduledQueryPlanSegment:
        return ScheduledQueryPlanSegment(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            rate=self.rate,
            timezone=self.timezone,
            window_days=self.window_days,
            retries=self.retries,
            attributes=self.attributes,
            external_ref=self.external_ref,
            starts_at=self.starts_at,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_query_plan_segment(code: str, label: str) -> ScheduledQueryPlanSegment:
    """Starts a scheduled query plan segment in status idle."""
    return ScheduledQueryPlanSegment(
        code=code,
        label=label,
        pinned=False,
        rate=0.0,
        timezone="",
        window_days=0,
        retries=0,
        attributes={},
        external_ref="",
        starts_at=0,
        title="",
        status=ScheduledQueryPlanSegmentStatus.IDLE,
    )


class ScheduledQueryPlanSegmentStore(Protocol):
    """Keeps scheduled query plan segments by code."""

    def find(self, code: str) -> ScheduledQueryPlanSegment | None: ...

    def save(self, item: ScheduledQueryPlanSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryPlanSegment]: ...


@dataclass
class MemoryScheduledQueryPlanSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryPlanSegment]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryPlanSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryPlanSegment) -> None:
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

    def list(self) -> list[ScheduledQueryPlanSegment]:
        out: list[ScheduledQueryPlanSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_plan_segment_store() -> ScheduledQueryPlanSegmentStore:
    return MemoryScheduledQueryPlanSegmentStore(items={}, order=[])


@dataclass
class CachedScheduledQueryPlanSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryPlanSegmentStore
    entries: dict[str, ScheduledQueryPlanSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryPlanSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryPlanSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryPlanSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryPlanSegment]:
        return self.inner.list()


def new_cached_scheduled_query_plan_segment_store(
    inner: MemoryScheduledQueryPlanSegmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryPlanSegmentStore:
    return CachedScheduledQueryPlanSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryPlanSegmentQuery:
    """Selects scheduled query plan segments. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryPlanSegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryPlanSegment]) -> list[ScheduledQueryPlanSegment]:
        matched: list[ScheduledQueryPlanSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_plan_segments(
    store: ScheduledQueryPlanSegmentStore,
    query: ScheduledQueryPlanSegmentQuery,
) -> list[ScheduledQueryPlanSegment]:
    return query.apply(store.list())


class ScheduledQueryPlanSegmentStep(Protocol):
    """One step of the scheduled query plan segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQueryPlanSegment, value: float) -> float: ...


@dataclass
class FlaggedScheduledQueryPlanSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledQueryPlanSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledQueryPlanSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledQueryPlanSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledQueryPlanSegmentStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ScheduledQueryPlanSegment, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class PercentScheduledQueryPlanSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledQueryPlanSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledQueryPlanSegmentEngine:
    """Runs the scheduled query plan segment steps in order and keeps a trace of each."""

    steps: list[ScheduledQueryPlanSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledQueryPlanSegment) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledQueryPlanSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_query_plan_segment_engine(flags: Registry) -> ScheduledQueryPlanSegmentEngine:
    return ScheduledQueryPlanSegmentEngine(
        steps=[FlaggedScheduledQueryPlanSegmentAdjuster(flags=flags, flag="scheduled-query-plan-segment-rolling", percent=0.7), CapScheduledQueryPlanSegmentAdjuster(cap=5793.0), ScheduledQueryPlanSegmentStartsAtOffsetAdjuster(weight=1.64), PercentScheduledQueryPlanSegmentAdjuster(percent=-14.2)],
        trace=[],
        floor=3.5,
        ceiling=88655.3,
    )


@dataclass
class ScheduledQueryPlanSegmentView:
    """How screens and exports show a scheduled query plan segment."""

    code: str
    label_text: str
    pinned: str
    rate: str
    timezone_text: str
    window_days: str
    retries: str
    external_ref: str
    starts_at: str
    title: str
    status_label: str


def to_scheduled_query_plan_segment_view(item: ScheduledQueryPlanSegment) -> ScheduledQueryPlanSegmentView:
    return ScheduledQueryPlanSegmentView(
        code=item.code,
        label_text=truncate(item.label, 40),
        pinned=f"{item.pinned}",
        rate=format(item.rate, ".2f"),
        timezone_text=item.timezone,
        window_days=str(item.window_days),
        retries=str(item.retries),
        external_ref=truncate(item.external_ref, 120),
        starts_at=str(item.starts_at),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_query_plan_segment_views(
    items: list[ScheduledQueryPlanSegment],
) -> list[ScheduledQueryPlanSegmentView]:
    views: list[ScheduledQueryPlanSegmentView] = []
    for item in items:
        views.append(to_scheduled_query_plan_segment_view(item))
    return views


def sum_scheduled_query_plan_segment_view(view: ScheduledQueryPlanSegmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_window_days = int(view.window_days)
    parsed_retries = int(view.retries)
    return parsed_rate + float(parsed_window_days) + float(parsed_retries)


def scheduled_query_plan_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_scheduled_query_plan_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-query-plan-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
