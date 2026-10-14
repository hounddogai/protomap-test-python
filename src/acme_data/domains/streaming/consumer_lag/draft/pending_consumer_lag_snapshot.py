"""Pending consumer lag snapshots: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PendingConsumerLagSnapshotStatus(StrEnum):
    """Where a pending consumer lag snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingConsumerLagSnapshot:
    """A pending consumer lag snapshot. Its code is unique within a tenant."""

    code: str
    name: str
    weight: float
    channel: str
    pinned: bool
    grace_days: int
    duration_minutes: int
    sample_rate: float
    ratio: float
    status: PendingConsumerLagSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsumerLagSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingConsumerLagSnapshotStatus) -> bool:
        match self.status:
            case PendingConsumerLagSnapshotStatus.DRAFT:
                match next_:
                    case PendingConsumerLagSnapshotStatus.ACTIVE:
                        return True
                return False
            case PendingConsumerLagSnapshotStatus.PENDING:
                return next_ == PendingConsumerLagSnapshotStatus.ACTIVE or next_ == PendingConsumerLagSnapshotStatus.SUSPENDED
            case PendingConsumerLagSnapshotStatus.ACTIVE:
                match next_:
                    case PendingConsumerLagSnapshotStatus.CLOSED:
                        return True
                return False
            case PendingConsumerLagSnapshotStatus.SUSPENDED:
                return next_ == PendingConsumerLagSnapshotStatus.CLOSED
        return False

    def move_to(self, next_: PendingConsumerLagSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consumer lag snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.duration_minutes) + float(self.grace_days), 2)

    def copy(self) -> PendingConsumerLagSnapshot:
        return PendingConsumerLagSnapshot(
            code=self.code,
            name=self.name,
            weight=self.weight,
            channel=self.channel,
            pinned=self.pinned,
            grace_days=self.grace_days,
            duration_minutes=self.duration_minutes,
            sample_rate=self.sample_rate,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_consumer_lag_snapshot(code: str, name: str) -> PendingConsumerLagSnapshot:
    """Starts a pending consumer lag snapshot in status draft."""
    return PendingConsumerLagSnapshot(
        code=code,
        name=name,
        weight=0.0,
        channel="",
        pinned=False,
        grace_days=0,
        duration_minutes=0,
        sample_rate=0.0,
        ratio=0.0,
        status=PendingConsumerLagSnapshotStatus.DRAFT,
    )


class PendingConsumerLagSnapshotStore(Protocol):
    """Keeps pending consumer lag snapshots by code."""

    def find(self, code: str) -> PendingConsumerLagSnapshot | None: ...

    def save(self, item: PendingConsumerLagSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsumerLagSnapshot]: ...


@dataclass
class MemoryPendingConsumerLagSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsumerLagSnapshot]
    order: list[str]

    def find(self, code: str) -> PendingConsumerLagSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsumerLagSnapshot) -> None:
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

    def list(self) -> list[PendingConsumerLagSnapshot]:
        out: list[PendingConsumerLagSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consumer_lag_snapshot_store() -> PendingConsumerLagSnapshotStore:
    return MemoryPendingConsumerLagSnapshotStore(items={}, order=[])


@dataclass
class CachedPendingConsumerLagSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsumerLagSnapshotStore
    entries: dict[str, PendingConsumerLagSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsumerLagSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsumerLagSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsumerLagSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsumerLagSnapshot]:
        return self.inner.list()


def new_cached_pending_consumer_lag_snapshot_store(
    inner: MemoryPendingConsumerLagSnapshotStore,
    ttl: int,
    clock: Clock,
) -> PendingConsumerLagSnapshotStore:
    return CachedPendingConsumerLagSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsumerLagSnapshotQuery:
    """Selects pending consumer lag snapshots. Empty fields match all."""

    channel: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsumerLagSnapshot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsumerLagSnapshot]) -> list[PendingConsumerLagSnapshot]:
        matched: list[PendingConsumerLagSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consumer_lag_snapshots(
    store: PendingConsumerLagSnapshotStore,
    query: PendingConsumerLagSnapshotQuery,
) -> list[PendingConsumerLagSnapshot]:
    return query.apply(store.list())


class PendingConsumerLagSnapshotModifier(Protocol):
    """One step of the pending consumer lag snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingConsumerLagSnapshot, value: float) -> float: ...


@dataclass
class RoundingPendingConsumerLagSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingConsumerLagSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPendingConsumerLagSnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingConsumerLagSnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingConsumerLagSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingConsumerLagSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelPendingConsumerLagSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: PendingConsumerLagSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingConsumerLagSnapshotGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: PendingConsumerLagSnapshot, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PendingConsumerLagSnapshotEngine:
    """Runs the pending consumer lag snapshot steps in order and keeps a trace of each."""

    steps: list[PendingConsumerLagSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingConsumerLagSnapshot) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[PendingConsumerLagSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_consumer_lag_snapshot_engine() -> PendingConsumerLagSnapshotEngine:
    return PendingConsumerLagSnapshotEngine(
        steps=[RoundingPendingConsumerLagSnapshotAdjuster(step=5.0), TieredPendingConsumerLagSnapshotAdjuster(bounds=[734.0, 6084.0, 6203.0], rates=[1.09, 0.95, 1.06]), MinimumPendingConsumerLagSnapshotAdjuster(minimum=35.0), ChannelPendingConsumerLagSnapshotAdjuster(factors={"east": 1.2, "online": 1.0}), PendingConsumerLagSnapshotGraceDaysOffsetAdjuster(weight=1.04)],
        trace=[],
        floor=0.1,
        ceiling=1370.6,
    )


@dataclass
class PendingConsumerLagSnapshotView:
    """How screens and exports show a pending consumer lag snapshot."""

    code: str
    name_text: str
    weight: str
    channel_text: str
    pinned: str
    grace_days_text: str
    duration_minutes: str
    sample_rate: str
    ratio_text: str
    status_label: str


def to_pending_consumer_lag_snapshot_view(item: PendingConsumerLagSnapshot) -> PendingConsumerLagSnapshotView:
    return PendingConsumerLagSnapshotView(
        code=truncate(item.code, 120),
        name_text=item.name,
        weight=format(item.weight, ".2f"),
        channel_text=item.channel,
        pinned=f"{item.pinned}",
        grace_days_text=str(item.grace_days),
        duration_minutes=str(item.duration_minutes),
        sample_rate=format(item.sample_rate, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_consumer_lag_snapshot_views(
    items: list[PendingConsumerLagSnapshot],
) -> list[PendingConsumerLagSnapshotView]:
    views: list[PendingConsumerLagSnapshotView] = []
    for item in items:
        views.append(to_pending_consumer_lag_snapshot_view(item))
    return views


def sum_pending_consumer_lag_snapshot_view(view: PendingConsumerLagSnapshotView) -> float:
    parsed_weight = float(view.weight)
    parsed_grace_days = int(view.grace_days_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_weight + float(parsed_grace_days) + float(parsed_duration_minutes)


def pending_consumer_lag_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_consumer_lag_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_consumer_lag_snapshot(score: float) -> str:
    """Names the band a pending consumer lag snapshot score falls in."""
    if score < 3.7:
        return "critical"
    if score < 30.6:
        return "elevated"
    return "low"
