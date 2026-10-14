"""Capped replay mappings: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.allocation.manual_replay_allocation import ManualReplayAllocation
from acme_data.domains.streaming.replay.allocation.manual_replay_tier import manual_replay_tier_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedReplayMappingStatus(StrEnum):
    """Where a capped replay mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedReplayMapping:
    """A capped replay mapping as the replay team keeps it."""

    code: str
    title: str
    null_ratio: float
    priority: int
    channel: str
    discount: float
    timezone: str
    score: float
    status: CappedReplayMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedReplayMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedReplayMappingStatus) -> bool:
        match self.status:
            case CappedReplayMappingStatus.NEW:
                return next_ == CappedReplayMappingStatus.QUEUED or next_ == CappedReplayMappingStatus.RUNNING
            case CappedReplayMappingStatus.QUEUED:
                match next_:
                    case CappedReplayMappingStatus.RUNNING:
                        return True
                return False
            case CappedReplayMappingStatus.RUNNING:
                match next_:
                    case CappedReplayMappingStatus.DONE:
                        return True
                return False
            case CappedReplayMappingStatus.DONE:
                match next_:
                    case CappedReplayMappingStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedReplayMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped replay mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped replay mapping'} {self.code}"

    def net_total(self) -> float:
        return round(self.score + float(self.priority), 2)

    def copy(self) -> CappedReplayMapping:
        return CappedReplayMapping(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            priority=self.priority,
            channel=self.channel,
            discount=self.discount,
            timezone=self.timezone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_replay_mapping(code: str, title: str) -> CappedReplayMapping:
    """Starts a capped replay mapping in status new."""
    return CappedReplayMapping(
        code=code,
        title=title,
        null_ratio=0.0,
        priority=0,
        channel="",
        discount=0.0,
        timezone="",
        score=0.0,
        status=CappedReplayMappingStatus.NEW,
    )


class CappedReplayMappingStore(Protocol):
    """Keeps capped replay mappings by code."""

    def find(self, code: str) -> CappedReplayMapping | None: ...

    def save(self, item: CappedReplayMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedReplayMapping]: ...


@dataclass
class MemoryCappedReplayMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedReplayMapping]
    order: list[str]

    def find(self, code: str) -> CappedReplayMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedReplayMapping) -> None:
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

    def list(self) -> list[CappedReplayMapping]:
        out: list[CappedReplayMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_replay_mapping_store() -> CappedReplayMappingStore:
    return MemoryCappedReplayMappingStore(items={}, order=[])


@dataclass
class CachedCappedReplayMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedReplayMappingStore
    entries: dict[str, CappedReplayMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedReplayMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedReplayMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedReplayMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedReplayMapping]:
        return self.inner.list()


def new_cached_capped_replay_mapping_store(
    inner: MemoryCappedReplayMappingStore,
    ttl: int,
    clock: Clock,
) -> CappedReplayMappingStore:
    return CachedCappedReplayMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedReplayMappingQuery:
    """Selects capped replay mappings. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedReplayMapping) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedReplayMapping]) -> list[CappedReplayMapping]:
        matched: list[CappedReplayMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_replay_mappings(
    store: CappedReplayMappingStore,
    query: CappedReplayMappingQuery,
) -> list[CappedReplayMapping]:
    return query.apply(store.list())


class CappedReplayMappingModifier(Protocol):
    """One step of the capped replay mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedReplayMapping, value: float) -> float: ...


@dataclass
class CappedReplayMappingNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: CappedReplayMapping, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingCappedReplayMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedReplayMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedReplayMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedReplayMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedReplayMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedReplayMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedReplayMappingEngine:
    """Runs the capped replay mapping steps in order and keeps a trace of each."""

    steps: list[CappedReplayMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedReplayMapping) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedReplayMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_replay_mapping_engine() -> CappedReplayMappingEngine:
    return CappedReplayMappingEngine(
        steps=[CappedReplayMappingNullRatioOffsetAdjuster(weight=0.09), RoundingCappedReplayMappingAdjuster(step=0.05), CapCappedReplayMappingAdjuster(cap=14705.0), PercentCappedReplayMappingAdjuster(percent=-16.3)],
        trace=[],
        floor=4.3,
        ceiling=96123.9,
    )


@dataclass
class CappedReplayMappingView:
    """How screens and exports show a capped replay mapping."""

    code: str
    title: str
    null_ratio: str
    priority_text: str
    channel: str
    discount: str
    timezone: str
    score_text: str
    status_label: str


def to_capped_replay_mapping_view(item: CappedReplayMapping) -> CappedReplayMappingView:
    return CappedReplayMappingView(
        code=item.code,
        title=truncate(item.title, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        priority_text=str(item.priority),
        channel=item.channel,
        discount=format(item.discount, ".2f"),
        timezone=item.timezone,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_replay_mapping_views(items: list[CappedReplayMapping]) -> list[CappedReplayMappingView]:
    views: list[CappedReplayMappingView] = []
    for item in items:
        views.append(to_capped_replay_mapping_view(item))
    return views


def sum_capped_replay_mapping_view(view: CappedReplayMappingView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_priority = int(view.priority_text)
    parsed_discount = float(view.discount)
    return parsed_null_ratio + float(parsed_priority) + parsed_discount


@dataclass
class CappedReplayMappingReport:
    """Totals of capped replay mappings by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_capped_replay_mapping_report(
    title: str,
    items: list[CappedReplayMapping],
    clock: Clock,
) -> CappedReplayMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedReplayMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_replay_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_replay_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_capped_replay_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-replay-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_replay_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_manual_replay_allocations_for_mapping(items: list[ManualReplayAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_capped_replay_mappings_from_allocation(items: list[ManualReplayAllocation]) -> list[CappedReplayMapping]:
    out: list[CappedReplayMapping] = []
    for item in items:
        derived = new_capped_replay_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_capped_replay_mapping(item: CappedReplayMapping) -> float:
    return manual_replay_tier_weight(6, True)
