"""Join path thresholds: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathThresholdStatus(StrEnum):
    """Where a join path threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathThreshold:
    """A join path threshold as the join path team keeps it."""

    code: str
    title: str
    retries: int
    unit: str
    starts_at: int
    reviewer: str
    category: str
    schema_version: int
    archived: bool
    channel: str
    row_count: int
    status: JoinPathThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathThresholdStatus) -> bool:
        match self.status:
            case JoinPathThresholdStatus.PLANNED:
                return next_ == JoinPathThresholdStatus.IN_PROGRESS or next_ == JoinPathThresholdStatus.COMPLETED
            case JoinPathThresholdStatus.SCHEDULED:
                match next_:
                    case JoinPathThresholdStatus.IN_PROGRESS:
                        return True
                return False
            case JoinPathThresholdStatus.IN_PROGRESS:
                return next_ == JoinPathThresholdStatus.COMPLETED or next_ == JoinPathThresholdStatus.CANCELLED
            case JoinPathThresholdStatus.COMPLETED:
                return next_ == JoinPathThresholdStatus.CANCELLED
        return False

    def move_to(self, next_: JoinPathThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'join path threshold'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.retries) - float(self.starts_at), 2)

    def copy(self) -> JoinPathThreshold:
        return JoinPathThreshold(
            code=self.code,
            title=self.title,
            retries=self.retries,
            unit=self.unit,
            starts_at=self.starts_at,
            reviewer=self.reviewer,
            category=self.category,
            schema_version=self.schema_version,
            archived=self.archived,
            channel=self.channel,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_join_path_threshold(code: str, title: str) -> JoinPathThreshold:
    """Starts a join path threshold in status planned."""
    return JoinPathThreshold(
        code=code,
        title=title,
        retries=0,
        unit="",
        starts_at=0,
        reviewer="",
        category="",
        schema_version=0,
        archived=False,
        channel="",
        row_count=0,
        status=JoinPathThresholdStatus.PLANNED,
    )


class JoinPathThresholdStore(Protocol):
    """Keeps join path thresholds by code."""

    def find(self, code: str) -> JoinPathThreshold | None: ...

    def save(self, item: JoinPathThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathThreshold]: ...


@dataclass
class MemoryJoinPathThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathThreshold]
    order: list[str]

    def find(self, code: str) -> JoinPathThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathThreshold) -> None:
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

    def list(self) -> list[JoinPathThreshold]:
        out: list[JoinPathThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_threshold_store() -> JoinPathThresholdStore:
    return MemoryJoinPathThresholdStore(items={}, order=[])


@dataclass
class CachedJoinPathThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathThresholdStore
    entries: dict[str, JoinPathThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathThreshold]:
        return self.inner.list()


def new_cached_join_path_threshold_store(
    inner: MemoryJoinPathThresholdStore,
    ttl: int,
    clock: Clock,
) -> JoinPathThresholdStore:
    return CachedJoinPathThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathThresholdQuery:
    """Selects join path thresholds. Empty fields match all."""

    unit: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathThreshold) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathThreshold]) -> list[JoinPathThreshold]:
        matched: list[JoinPathThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_thresholds(
    store: JoinPathThresholdStore,
    query: JoinPathThresholdQuery,
) -> list[JoinPathThreshold]:
    return query.apply(store.list())


class JoinPathThresholdModifier(Protocol):
    """One step of the join path threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathThreshold, value: float) -> float: ...


@dataclass
class MinimumJoinPathThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingJoinPathThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapJoinPathThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathThresholdStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: JoinPathThreshold, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class FlaggedJoinPathThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitJoinPathThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: JoinPathThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class JoinPathThresholdEngine:
    """Runs the join path threshold steps in order and keeps a trace of each."""

    steps: list[JoinPathThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathThreshold) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_threshold_engine(flags: Registry) -> JoinPathThresholdEngine:
    return JoinPathThresholdEngine(
        steps=[MinimumJoinPathThresholdAdjuster(minimum=40.0), RoundingJoinPathThresholdAdjuster(step=1.0), CapJoinPathThresholdAdjuster(cap=5727.0), JoinPathThresholdStartsAtOffsetAdjuster(weight=1.28), FlaggedJoinPathThresholdAdjuster(flags=flags, flag="join-path-threshold-global", percent=1.1), UnitJoinPathThresholdAdjuster(factors={"east": 0.86, "online": 0.82, "north": 0.84})],
        trace=[],
        floor=1.4,
        ceiling=31138.2,
    )


@dataclass
class JoinPathThresholdReport:
    """Totals of join path thresholds by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_join_path_threshold_report(
    title: str,
    items: list[JoinPathThreshold],
    clock: Clock,
) -> JoinPathThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_join_path_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_join_path_threshold(score: float) -> str:
    """Names the band a join path threshold score falls in."""
    if score < 16.5:
        return "elevated"
    if score < 64.9:
        return "high"
    if score < 93.5:
        return "critical"
    return "minimal"
