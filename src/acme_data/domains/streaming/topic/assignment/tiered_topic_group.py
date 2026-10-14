"""Tiered topic groups: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredTopicGroupStatus(StrEnum):
    """Where a tiered topic group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredTopicGroup:
    """A tiered topic group as the topic team keeps it."""

    code: str
    name: str
    timezone: str
    watermark: int
    archived: bool
    visible: bool
    segment: str
    bytes_scanned: int
    expires_at: int
    channel: str
    minimum: float
    status: TieredTopicGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTopicGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredTopicGroupStatus) -> bool:
        match self.status:
            case TieredTopicGroupStatus.REQUESTED:
                return next_ == TieredTopicGroupStatus.GRANTED
            case TieredTopicGroupStatus.GRANTED:
                match next_:
                    case TieredTopicGroupStatus.REVOKED:
                        return True
                return False
            case TieredTopicGroupStatus.REVOKED:
                match next_:
                    case TieredTopicGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredTopicGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered topic group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(self.minimum - float(self.bytes_scanned), 2)

    def copy(self) -> TieredTopicGroup:
        return TieredTopicGroup(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            watermark=self.watermark,
            archived=self.archived,
            visible=self.visible,
            segment=self.segment,
            bytes_scanned=self.bytes_scanned,
            expires_at=self.expires_at,
            channel=self.channel,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_topic_group(code: str, name: str) -> TieredTopicGroup:
    """Starts a tiered topic group in status requested."""
    return TieredTopicGroup(
        code=code,
        name=name,
        timezone="",
        watermark=0,
        archived=False,
        visible=False,
        segment="",
        bytes_scanned=0,
        expires_at=0,
        channel="",
        minimum=0.0,
        status=TieredTopicGroupStatus.REQUESTED,
    )


class TieredTopicGroupStore(Protocol):
    """Keeps tiered topic groups by code."""

    def find(self, code: str) -> TieredTopicGroup | None: ...

    def save(self, item: TieredTopicGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredTopicGroup]: ...


@dataclass
class MemoryTieredTopicGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredTopicGroup]
    order: list[str]

    def find(self, code: str) -> TieredTopicGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredTopicGroup) -> None:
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

    def list(self) -> list[TieredTopicGroup]:
        out: list[TieredTopicGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_topic_group_store() -> TieredTopicGroupStore:
    return MemoryTieredTopicGroupStore(items={}, order=[])


@dataclass
class CachedTieredTopicGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredTopicGroupStore
    entries: dict[str, TieredTopicGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredTopicGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredTopicGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredTopicGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredTopicGroup]:
        return self.inner.list()


def new_cached_tiered_topic_group_store(
    inner: MemoryTieredTopicGroupStore,
    ttl: int,
    clock: Clock,
) -> TieredTopicGroupStore:
    return CachedTieredTopicGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredTopicGroupQuery:
    """Selects tiered topic groups. Empty fields match all."""

    segment: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredTopicGroup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredTopicGroup]) -> list[TieredTopicGroup]:
        matched: list[TieredTopicGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_topic_groups(store: TieredTopicGroupStore, query: TieredTopicGroupQuery) -> list[TieredTopicGroup]:
    return query.apply(store.list())


class TieredTopicGroupModifier(Protocol):
    """One step of the tiered topic group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredTopicGroup, value: float) -> float: ...


@dataclass
class SegmentTieredTopicGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredTopicGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTopicGroupMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: TieredTopicGroup, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class TieredTieredTopicGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredTopicGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredTopicGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredTopicGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTieredTopicGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredTopicGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredTopicGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredTopicGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTopicGroupEngine:
    """Runs the tiered topic group steps in order and keeps a trace of each."""

    steps: list[TieredTopicGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredTopicGroup) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredTopicGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_topic_group_engine() -> TieredTopicGroupEngine:
    return TieredTopicGroupEngine(
        steps=[SegmentTieredTopicGroupAdjuster(factors={"central": 0.76}), TieredTopicGroupMinimumOffsetAdjuster(weight=0.63), TieredTieredTopicGroupAdjuster(bounds=[4331.0, 5242.0, 8830.0, 9033.0], rates=[1.16, 1.03, 1.02, 0.87]), RoundingTieredTopicGroupAdjuster(step=0.25), PercentTieredTopicGroupAdjuster(percent=3.5), CapTieredTopicGroupAdjuster(cap=39580.0)],
        trace=[],
        floor=0.5,
        ceiling=58014.7,
    )


def probe_tiered_topic_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-topic-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_topic_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15697.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15697.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_topic_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
