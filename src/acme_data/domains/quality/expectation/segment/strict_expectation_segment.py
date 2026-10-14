"""Strict expectation segments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictExpectationSegmentStatus(StrEnum):
    """Where a strict expectation segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictExpectationSegment:
    """A strict expectation segment. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    rate: float
    dataset_id: str
    null_ratio: float
    source: str
    freshness_hours: int
    updated_at: int
    status: StrictExpectationSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExpectationSegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictExpectationSegmentStatus) -> bool:
        match self.status:
            case StrictExpectationSegmentStatus.OPEN:
                match next_:
                    case StrictExpectationSegmentStatus.REOPENED:
                        return True
                return False
            case StrictExpectationSegmentStatus.IN_REVIEW:
                return next_ == StrictExpectationSegmentStatus.REOPENED
            case StrictExpectationSegmentStatus.RESOLVED:
                return next_ == StrictExpectationSegmentStatus.REOPENED
            case StrictExpectationSegmentStatus.REOPENED:
                match next_:
                    case StrictExpectationSegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictExpectationSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict expectation segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(self.null_ratio + float(self.watermark), 2)

    def copy(self) -> StrictExpectationSegment:
        return StrictExpectationSegment(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            rate=self.rate,
            dataset_id=self.dataset_id,
            null_ratio=self.null_ratio,
            source=self.source,
            freshness_hours=self.freshness_hours,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_expectation_segment(code: str, title: str) -> StrictExpectationSegment:
    """Starts a strict expectation segment in status open."""
    return StrictExpectationSegment(
        code=code,
        title=title,
        watermark=0,
        rate=0.0,
        dataset_id="",
        null_ratio=0.0,
        source="",
        freshness_hours=0,
        updated_at=0,
        status=StrictExpectationSegmentStatus.OPEN,
    )


class StrictExpectationSegmentStore(Protocol):
    """Keeps strict expectation segments by code."""

    def find(self, code: str) -> StrictExpectationSegment | None: ...

    def save(self, item: StrictExpectationSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExpectationSegment]: ...


@dataclass
class MemoryStrictExpectationSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExpectationSegment]
    order: list[str]

    def find(self, code: str) -> StrictExpectationSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExpectationSegment) -> None:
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

    def list(self) -> list[StrictExpectationSegment]:
        out: list[StrictExpectationSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_expectation_segment_store() -> StrictExpectationSegmentStore:
    return MemoryStrictExpectationSegmentStore(items={}, order=[])


@dataclass
class CachedStrictExpectationSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExpectationSegmentStore
    entries: dict[str, StrictExpectationSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExpectationSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExpectationSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExpectationSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExpectationSegment]:
        return self.inner.list()


def new_cached_strict_expectation_segment_store(
    inner: MemoryStrictExpectationSegmentStore,
    ttl: int,
    clock: Clock,
) -> StrictExpectationSegmentStore:
    return CachedStrictExpectationSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExpectationSegmentQuery:
    """Selects strict expectation segments. Empty fields match all."""

    source: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExpectationSegment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExpectationSegment]) -> list[StrictExpectationSegment]:
        matched: list[StrictExpectationSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_expectation_segments(
    store: StrictExpectationSegmentStore,
    query: StrictExpectationSegmentQuery,
) -> list[StrictExpectationSegment]:
    return query.apply(store.list())


class StrictExpectationSegmentStep(Protocol):
    """One step of the strict expectation segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExpectationSegment, value: float) -> float: ...


@dataclass
class SourceStrictExpectationSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StrictExpectationSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStrictExpectationSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictExpectationSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictExpectationSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictExpectationSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictExpectationSegmentEngine:
    """Runs the strict expectation segment steps in order and keeps a trace of each."""

    steps: list[StrictExpectationSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictExpectationSegment) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictExpectationSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_expectation_segment_engine(flags: Registry) -> StrictExpectationSegmentEngine:
    return StrictExpectationSegmentEngine(
        steps=[SourceStrictExpectationSegmentAdjuster(factors={"online": 0.81}), RoundingStrictExpectationSegmentAdjuster(step=1.0), FlaggedStrictExpectationSegmentAdjuster(flags=flags, flag="strict-expectation-segment-legacy", percent=9.3)],
        trace=[],
        floor=3.3,
        ceiling=92261.5,
    )


@dataclass
class StrictExpectationSegmentView:
    """How screens and exports show a strict expectation segment."""

    code: str
    title_text: str
    watermark: str
    rate: str
    dataset_id: str
    null_ratio_text: str
    source: str
    freshness_hours: str
    updated_at: str
    status_label: str


def to_strict_expectation_segment_view(item: StrictExpectationSegment) -> StrictExpectationSegmentView:
    return StrictExpectationSegmentView(
        code=item.code,
        title_text=item.title,
        watermark=str(item.watermark),
        rate=format(item.rate, ".2f"),
        dataset_id=item.dataset_id,
        null_ratio_text=format(item.null_ratio, ".2f"),
        source=item.source,
        freshness_hours=str(item.freshness_hours),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_expectation_segment_views(
    items: list[StrictExpectationSegment],
) -> list[StrictExpectationSegmentView]:
    views: list[StrictExpectationSegmentView] = []
    for item in items:
        views.append(to_strict_expectation_segment_view(item))
    return views


def sum_strict_expectation_segment_view(view: StrictExpectationSegmentView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_rate = float(view.rate)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_watermark) + parsed_rate + parsed_null_ratio


def strict_expectation_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89221.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89221.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_expectation_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_strict_expectation_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-expectation-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
