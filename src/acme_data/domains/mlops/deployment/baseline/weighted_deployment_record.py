"""Weighted deployment records: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class WeightedDeploymentRecordStatus(StrEnum):
    """Where a weighted deployment record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedDeploymentRecord:
    """A weighted deployment record. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    null_ratio: float
    rate: float
    contact_email: str
    status: WeightedDeploymentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeploymentRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeploymentRecordStatus) -> bool:
        match self.status:
            case WeightedDeploymentRecordStatus.IDLE:
                return next_ == WeightedDeploymentRecordStatus.WARMING or next_ == WeightedDeploymentRecordStatus.STOPPED
            case WeightedDeploymentRecordStatus.WARMING:
                match next_:
                    case WeightedDeploymentRecordStatus.STOPPED:
                        return True
                return False
            case WeightedDeploymentRecordStatus.READY:
                return next_ == WeightedDeploymentRecordStatus.STOPPED
            case WeightedDeploymentRecordStatus.DRAINING:
                match next_:
                    case WeightedDeploymentRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedDeploymentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted deployment record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'weighted deployment record'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.null_ratio - self.rate, 2)

    def copy(self) -> WeightedDeploymentRecord:
        return WeightedDeploymentRecord(
            code=self.code,
            title=self.title,
            channel=self.channel,
            null_ratio=self.null_ratio,
            rate=self.rate,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_deployment_record(code: str, title: str) -> WeightedDeploymentRecord:
    """Starts a weighted deployment record in status idle."""
    return WeightedDeploymentRecord(
        code=code,
        title=title,
        channel="",
        null_ratio=0.0,
        rate=0.0,
        contact_email="",
        status=WeightedDeploymentRecordStatus.IDLE,
    )


class WeightedDeploymentRecordStore(Protocol):
    """Keeps weighted deployment records by code."""

    def find(self, code: str) -> WeightedDeploymentRecord | None: ...

    def save(self, item: WeightedDeploymentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDeploymentRecord]: ...


@dataclass
class MemoryWeightedDeploymentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDeploymentRecord]
    order: list[str]

    def find(self, code: str) -> WeightedDeploymentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDeploymentRecord) -> None:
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

    def list(self) -> list[WeightedDeploymentRecord]:
        out: list[WeightedDeploymentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_deployment_record_store() -> WeightedDeploymentRecordStore:
    return MemoryWeightedDeploymentRecordStore(items={}, order=[])


@dataclass
class CachedWeightedDeploymentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDeploymentRecordStore
    entries: dict[str, WeightedDeploymentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDeploymentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDeploymentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDeploymentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDeploymentRecord]:
        return self.inner.list()


def new_cached_weighted_deployment_record_store(
    inner: MemoryWeightedDeploymentRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedDeploymentRecordStore:
    return CachedWeightedDeploymentRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDeploymentRecordQuery:
    """Selects weighted deployment records. Empty fields match all."""

    channel: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDeploymentRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDeploymentRecord]) -> list[WeightedDeploymentRecord]:
        matched: list[WeightedDeploymentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_deployment_records(
    store: WeightedDeploymentRecordStore,
    query: WeightedDeploymentRecordQuery,
) -> list[WeightedDeploymentRecord]:
    return query.apply(store.list())


class WeightedDeploymentRecordAdjuster(Protocol):
    """One step of the weighted deployment record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDeploymentRecord, value: float) -> float: ...


@dataclass
class PercentWeightedDeploymentRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedDeploymentRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedDeploymentRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedDeploymentRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelWeightedDeploymentRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedDeploymentRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedDeploymentRecordRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: WeightedDeploymentRecord, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class WeightedDeploymentRecordEngine:
    """Runs the weighted deployment record steps in order and keeps a trace of each."""

    steps: list[WeightedDeploymentRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedDeploymentRecord) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[WeightedDeploymentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_deployment_record_engine() -> WeightedDeploymentRecordEngine:
    return WeightedDeploymentRecordEngine(
        steps=[PercentWeightedDeploymentRecordAdjuster(percent=19.3), TieredWeightedDeploymentRecordAdjuster(bounds=[4671.0, 6856.0, 7498.0, 9809.0], rates=[1.05, 0.87, 1.03, 1.14]), ChannelWeightedDeploymentRecordAdjuster(factors={"north": 1.17, "east": 1.22}), WeightedDeploymentRecordRateOffsetAdjuster(weight=1.07)],
        trace=[],
        floor=4.9,
        ceiling=50926.4,
    )


def weighted_deployment_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def weighted_deployment_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12788.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12788.0:
            break
        spent += amount
        accepted += 1
    return accepted
