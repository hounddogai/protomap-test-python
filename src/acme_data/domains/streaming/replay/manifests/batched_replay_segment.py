"""Batched replay segments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BatchedReplaySegmentStatus(StrEnum):
    """Where a batched replay segment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedReplaySegment:
    """A batched replay segment. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    name: str
    tags: list[str]
    sample_rate: float
    label: str
    column: str
    phone: str
    margin: float
    locale: str
    status: BatchedReplaySegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedReplaySegmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedReplaySegmentStatus) -> bool:
        match self.status:
            case BatchedReplaySegmentStatus.PROPOSED:
                match next_:
                    case BatchedReplaySegmentStatus.APPROVED | BatchedReplaySegmentStatus.WITHDRAWN:
                        return True
                return False
            case BatchedReplaySegmentStatus.APPROVED:
                match next_:
                    case BatchedReplaySegmentStatus.REJECTED | BatchedReplaySegmentStatus.WITHDRAWN:
                        return True
                return False
            case BatchedReplaySegmentStatus.REJECTED:
                match next_:
                    case BatchedReplaySegmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedReplaySegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched replay segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched replay segment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_exposure(self) -> float:
        return round(self.rate * self.margin, 2)

    def copy(self) -> BatchedReplaySegment:
        return BatchedReplaySegment(
            code=self.code,
            title=self.title,
            rate=self.rate,
            name=self.name,
            tags=self.tags,
            sample_rate=self.sample_rate,
            label=self.label,
            column=self.column,
            phone=self.phone,
            margin=self.margin,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_replay_segment(code: str, title: str) -> BatchedReplaySegment:
    """Starts a batched replay segment in status proposed."""
    return BatchedReplaySegment(
        code=code,
        title=title,
        rate=0.0,
        name="",
        tags=[],
        sample_rate=0.0,
        label="",
        column="",
        phone="",
        margin=0.0,
        locale="",
        status=BatchedReplaySegmentStatus.PROPOSED,
    )


class BatchedReplaySegmentStore(Protocol):
    """Keeps batched replay segments by code."""

    def find(self, code: str) -> BatchedReplaySegment | None: ...

    def save(self, item: BatchedReplaySegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedReplaySegment]: ...


@dataclass
class MemoryBatchedReplaySegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedReplaySegment]
    order: list[str]

    def find(self, code: str) -> BatchedReplaySegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedReplaySegment) -> None:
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

    def list(self) -> list[BatchedReplaySegment]:
        out: list[BatchedReplaySegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_replay_segment_store() -> BatchedReplaySegmentStore:
    return MemoryBatchedReplaySegmentStore(items={}, order=[])


@dataclass
class CachedBatchedReplaySegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedReplaySegmentStore
    entries: dict[str, BatchedReplaySegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedReplaySegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedReplaySegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedReplaySegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedReplaySegment]:
        return self.inner.list()


def new_cached_batched_replay_segment_store(
    inner: MemoryBatchedReplaySegmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedReplaySegmentStore:
    return CachedBatchedReplaySegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedReplaySegmentQuery:
    """Selects batched replay segments. Empty fields match all."""

    locale: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedReplaySegment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedReplaySegment]) -> list[BatchedReplaySegment]:
        matched: list[BatchedReplaySegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_replay_segments(
    store: BatchedReplaySegmentStore,
    query: BatchedReplaySegmentQuery,
) -> list[BatchedReplaySegment]:
    return query.apply(store.list())


class BatchedReplaySegmentAdjuster(Protocol):
    """One step of the batched replay segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedReplaySegment, value: float) -> float: ...


@dataclass
class PercentBatchedReplaySegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedReplaySegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedReplaySegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedReplaySegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBatchedReplaySegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedReplaySegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapBatchedReplaySegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedReplaySegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedBatchedReplaySegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedReplaySegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedReplaySegmentSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: BatchedReplaySegment, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class BatchedReplaySegmentEngine:
    """Runs the batched replay segment steps in order and keeps a trace of each."""

    steps: list[BatchedReplaySegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedReplaySegment) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedReplaySegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_replay_segment_engine(flags: Registry) -> BatchedReplaySegmentEngine:
    return BatchedReplaySegmentEngine(
        steps=[PercentBatchedReplaySegmentAdjuster(percent=-6.2), RoundingBatchedReplaySegmentAdjuster(step=0.05), MinimumBatchedReplaySegmentAdjuster(minimum=34.7), CapBatchedReplaySegmentAdjuster(cap=16683.0), FlaggedBatchedReplaySegmentAdjuster(flags=flags, flag="batched-replay-segment-rolling", percent=-2.7), BatchedReplaySegmentSampleRateOffsetAdjuster(weight=1.26)],
        trace=[],
        floor=0.5,
        ceiling=37795.3,
    )


@dataclass
class BatchedReplaySegmentView:
    """How screens and exports show a batched replay segment."""

    code: str
    title_text: str
    rate: str
    name: str
    sample_rate: str
    label: str
    column_text: str
    phone: str
    margin: str
    locale: str
    status_label: str


def to_batched_replay_segment_view(item: BatchedReplaySegment) -> BatchedReplaySegmentView:
    return BatchedReplaySegmentView(
        code=truncate(item.code, 120),
        title_text=item.title,
        rate=format(item.rate, ".2f"),
        name=truncate(item.name, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        label=item.label,
        column_text=item.column,
        phone=item.phone,
        margin=format(item.margin, ".2f"),
        locale=truncate(item.locale, 40),
        status_label=f"{item.status}".upper(),
    )


def to_batched_replay_segment_views(items: list[BatchedReplaySegment]) -> list[BatchedReplaySegmentView]:
    views: list[BatchedReplaySegmentView] = []
    for item in items:
        views.append(to_batched_replay_segment_view(item))
    return views


def sum_batched_replay_segment_view(view: BatchedReplaySegmentView) -> float:
    parsed_rate = float(view.rate)
    parsed_sample_rate = float(view.sample_rate)
    parsed_margin = float(view.margin)
    return parsed_rate + parsed_sample_rate + parsed_margin


def batched_replay_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def batched_replay_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_replay_segment(score: float) -> str:
    """Names the band a batched replay segment score falls in."""
    if score < 48.1:
        return "high"
    if score < 48.7:
        return "ok"
    if score < 73.3:
        return "medium"
    return "watch"
