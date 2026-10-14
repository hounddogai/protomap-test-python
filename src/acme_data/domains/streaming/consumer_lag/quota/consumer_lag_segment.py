"""Consumer lag segments: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagSegmentStatus(StrEnum):
    """Where a consumer lag segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsumerLagSegment:
    """A consumer lag segment as the consumer lag team keeps it."""

    code: str
    title: str
    drift: float
    capacity: int
    category: str
    discount: float
    timezone: str
    tags: list[str]
    archived: bool
    status: ConsumerLagSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagSegmentStatus) -> bool:
        match self.status:
            case ConsumerLagSegmentStatus.DRAFT:
                return next_ == ConsumerLagSegmentStatus.PENDING or next_ == ConsumerLagSegmentStatus.ACTIVE
            case ConsumerLagSegmentStatus.PENDING:
                match next_:
                    case ConsumerLagSegmentStatus.SUSPENDED:
                        return True
                return False
            case ConsumerLagSegmentStatus.ACTIVE:
                match next_:
                    case ConsumerLagSegmentStatus.SUSPENDED | ConsumerLagSegmentStatus.CLOSED:
                        return True
                return False
            case ConsumerLagSegmentStatus.SUSPENDED:
                match next_:
                    case ConsumerLagSegmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(float(self.capacity) * self.drift, 2)

    def copy(self) -> ConsumerLagSegment:
        return ConsumerLagSegment(
            code=self.code,
            title=self.title,
            drift=self.drift,
            capacity=self.capacity,
            category=self.category,
            discount=self.discount,
            timezone=self.timezone,
            tags=self.tags,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consumer_lag_segment(code: str, title: str) -> ConsumerLagSegment:
    """Starts a consumer lag segment in status draft."""
    return ConsumerLagSegment(
        code=code,
        title=title,
        drift=0.0,
        capacity=0,
        category="",
        discount=0.0,
        timezone="",
        tags=[],
        archived=False,
        status=ConsumerLagSegmentStatus.DRAFT,
    )


class ConsumerLagSegmentStore(Protocol):
    """Keeps consumer lag segments by code."""

    def find(self, code: str) -> ConsumerLagSegment | None: ...

    def save(self, item: ConsumerLagSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagSegment]: ...


@dataclass
class MemoryConsumerLagSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagSegment]
    order: list[str]

    def find(self, code: str) -> ConsumerLagSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagSegment) -> None:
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

    def list(self) -> list[ConsumerLagSegment]:
        out: list[ConsumerLagSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_segment_store() -> ConsumerLagSegmentStore:
    return MemoryConsumerLagSegmentStore(items={}, order=[])


@dataclass
class CachedConsumerLagSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagSegmentStore
    entries: dict[str, ConsumerLagSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagSegment]:
        return self.inner.list()


def new_cached_consumer_lag_segment_store(
    inner: MemoryConsumerLagSegmentStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagSegmentStore:
    return CachedConsumerLagSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagSegmentQuery:
    """Selects consumer lag segments. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagSegment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagSegment]) -> list[ConsumerLagSegment]:
        matched: list[ConsumerLagSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_segments(
    store: ConsumerLagSegmentStore,
    query: ConsumerLagSegmentQuery,
) -> list[ConsumerLagSegment]:
    return query.apply(store.list())


class ConsumerLagSegmentAdjuster(Protocol):
    """One step of the consumer lag segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagSegment, value: float) -> float: ...


@dataclass
class TieredConsumerLagSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsumerLagSegmentDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ConsumerLagSegment, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CapConsumerLagSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConsumerLagSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryConsumerLagSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ConsumerLagSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentConsumerLagSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsumerLagSegmentEngine:
    """Runs the consumer lag segment steps in order and keeps a trace of each."""

    steps: list[ConsumerLagSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagSegment) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_segment_engine() -> ConsumerLagSegmentEngine:
    return ConsumerLagSegmentEngine(
        steps=[TieredConsumerLagSegmentAdjuster(bounds=[1502.0, 4136.0], rates=[1.15, 0.84]), ConsumerLagSegmentDriftOffsetAdjuster(weight=0.27), CapConsumerLagSegmentAdjuster(cap=30660.0), MinimumConsumerLagSegmentAdjuster(minimum=14.0), CategoryConsumerLagSegmentAdjuster(factors={"north": 0.96, "online": 1.11}), PercentConsumerLagSegmentAdjuster(percent=-9.7)],
        trace=[],
        floor=2.6,
        ceiling=49177.5,
    )


@dataclass
class ConsumerLagSegmentView:
    """How screens and exports show a consumer lag segment."""

    code_text: str
    title: str
    drift_text: str
    capacity: str
    category: str
    discount: str
    timezone: str
    archived_text: str
    status_label: str


def to_consumer_lag_segment_view(item: ConsumerLagSegment) -> ConsumerLagSegmentView:
    return ConsumerLagSegmentView(
        code_text=truncate(item.code, 80),
        title=item.title,
        drift_text=format(item.drift, ".2f"),
        capacity=str(item.capacity),
        category=item.category,
        discount=format(item.discount, ".2f"),
        timezone=item.timezone,
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_segment_views(items: list[ConsumerLagSegment]) -> list[ConsumerLagSegmentView]:
    views: list[ConsumerLagSegmentView] = []
    for item in items:
        views.append(to_consumer_lag_segment_view(item))
    return views


def sum_consumer_lag_segment_view(view: ConsumerLagSegmentView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_capacity = int(view.capacity)
    parsed_discount = float(view.discount)
    return parsed_drift + float(parsed_capacity) + parsed_discount


@dataclass
class ConsumerLagSegmentReport:
    """Totals of consumer lag segments by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_consumer_lag_segment_report(
    title: str,
    items: list[ConsumerLagSegment],
    clock: Clock,
) -> ConsumerLagSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consumer_lag_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def consumer_lag_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
