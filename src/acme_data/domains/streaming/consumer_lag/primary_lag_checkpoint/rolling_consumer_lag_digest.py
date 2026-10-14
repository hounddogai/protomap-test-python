"""Rolling consumer lag digests: the record, its stores, calculation, views, and policies."""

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


class RollingConsumerLagDigestStatus(StrEnum):
    """Where a rolling consumer lag digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingConsumerLagDigest:
    """A rolling consumer lag digest as the consumer lag team keeps it."""

    code: str
    name: str
    capacity: int
    score: float
    ends_at: int
    floor_value: float
    sample_rate: float
    column: str
    status: RollingConsumerLagDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConsumerLagDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingConsumerLagDigestStatus) -> bool:
        match self.status:
            case RollingConsumerLagDigestStatus.PLANNED:
                return next_ == RollingConsumerLagDigestStatus.COMPLETED or next_ == RollingConsumerLagDigestStatus.CANCELLED
            case RollingConsumerLagDigestStatus.SCHEDULED:
                return next_ == RollingConsumerLagDigestStatus.COMPLETED
            case RollingConsumerLagDigestStatus.IN_PROGRESS:
                return next_ == RollingConsumerLagDigestStatus.COMPLETED
            case RollingConsumerLagDigestStatus.COMPLETED:
                match next_:
                    case RollingConsumerLagDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConsumerLagDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling consumer lag digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling consumer lag digest'} {self.code}"

    def effective_total(self) -> float:
        return round(self.score - float(self.capacity), 2)

    def copy(self) -> RollingConsumerLagDigest:
        return RollingConsumerLagDigest(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            score=self.score,
            ends_at=self.ends_at,
            floor_value=self.floor_value,
            sample_rate=self.sample_rate,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_consumer_lag_digest(code: str, name: str) -> RollingConsumerLagDigest:
    """Starts a rolling consumer lag digest in status planned."""
    return RollingConsumerLagDigest(
        code=code,
        name=name,
        capacity=0,
        score=0.0,
        ends_at=0,
        floor_value=0.0,
        sample_rate=0.0,
        column="",
        status=RollingConsumerLagDigestStatus.PLANNED,
    )


class RollingConsumerLagDigestStore(Protocol):
    """Keeps rolling consumer lag digests by code."""

    def find(self, code: str) -> RollingConsumerLagDigest | None: ...

    def save(self, item: RollingConsumerLagDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConsumerLagDigest]: ...


@dataclass
class MemoryRollingConsumerLagDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConsumerLagDigest]
    order: list[str]

    def find(self, code: str) -> RollingConsumerLagDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConsumerLagDigest) -> None:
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

    def list(self) -> list[RollingConsumerLagDigest]:
        out: list[RollingConsumerLagDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_consumer_lag_digest_store() -> RollingConsumerLagDigestStore:
    return MemoryRollingConsumerLagDigestStore(items={}, order=[])


@dataclass
class CachedRollingConsumerLagDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConsumerLagDigestStore
    entries: dict[str, RollingConsumerLagDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConsumerLagDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConsumerLagDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConsumerLagDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConsumerLagDigest]:
        return self.inner.list()


def new_cached_rolling_consumer_lag_digest_store(
    inner: MemoryRollingConsumerLagDigestStore,
    ttl: int,
    clock: Clock,
) -> RollingConsumerLagDigestStore:
    return CachedRollingConsumerLagDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConsumerLagDigestQuery:
    """Selects rolling consumer lag digests. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConsumerLagDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConsumerLagDigest]) -> list[RollingConsumerLagDigest]:
        matched: list[RollingConsumerLagDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_consumer_lag_digests(
    store: RollingConsumerLagDigestStore,
    query: RollingConsumerLagDigestQuery,
) -> list[RollingConsumerLagDigest]:
    return query.apply(store.list())


class RollingConsumerLagDigestModifier(Protocol):
    """One step of the rolling consumer lag digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingConsumerLagDigest, value: float) -> float: ...


@dataclass
class MinimumRollingConsumerLagDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingConsumerLagDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameRollingConsumerLagDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingConsumerLagDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollingConsumerLagDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingConsumerLagDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingConsumerLagDigestCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: RollingConsumerLagDigest, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class TieredRollingConsumerLagDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingConsumerLagDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingConsumerLagDigestEngine:
    """Runs the rolling consumer lag digest steps in order and keeps a trace of each."""

    steps: list[RollingConsumerLagDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingConsumerLagDigest) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingConsumerLagDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_consumer_lag_digest_engine(flags: Registry) -> RollingConsumerLagDigestEngine:
    return RollingConsumerLagDigestEngine(
        steps=[MinimumRollingConsumerLagDigestAdjuster(minimum=16.4), NameRollingConsumerLagDigestAdjuster(factors={"online": 1.19}), FlaggedRollingConsumerLagDigestAdjuster(flags=flags, flag="rolling-consumer-lag-digest-adaptive", percent=-2.2), RollingConsumerLagDigestCapacityOffsetAdjuster(weight=0.13), TieredRollingConsumerLagDigestAdjuster(bounds=[288.0, 2327.0, 6526.0], rates=[1.12, 0.88, 0.87])],
        trace=[],
        floor=0.6,
        ceiling=34340.6,
    )


@dataclass
class RollingConsumerLagDigestView:
    """How screens and exports show a rolling consumer lag digest."""

    code: str
    name: str
    capacity: str
    score_text: str
    ends_at_text: str
    floor_value: str
    sample_rate: str
    column: str
    status_label: str


def to_rolling_consumer_lag_digest_view(item: RollingConsumerLagDigest) -> RollingConsumerLagDigestView:
    return RollingConsumerLagDigestView(
        code=item.code,
        name=truncate(item.name, 120),
        capacity=str(item.capacity),
        score_text=format(item.score, ".2f"),
        ends_at_text=str(item.ends_at),
        floor_value=format(item.floor_value, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_consumer_lag_digest_views(
    items: list[RollingConsumerLagDigest],
) -> list[RollingConsumerLagDigestView]:
    views: list[RollingConsumerLagDigestView] = []
    for item in items:
        views.append(to_rolling_consumer_lag_digest_view(item))
    return views


def sum_rolling_consumer_lag_digest_view(view: RollingConsumerLagDigestView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_score = float(view.score_text)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_capacity) + parsed_score + float(parsed_ends_at)


def rolling_consumer_lag_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_rolling_consumer_lag_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-consumer-lag-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
