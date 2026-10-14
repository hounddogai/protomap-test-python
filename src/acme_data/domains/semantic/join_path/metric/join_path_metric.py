"""Join path metrics: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.exception.dimension_schedule import (
    DimensionSchedule,
    dimension_schedule_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class JoinPathMetricStatus(StrEnum):
    """Where a join path metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class JoinPathMetric:
    """A join path metric as the join path team keeps it."""

    code: str
    name: str
    sequence: int
    starts_at: int
    attributes: dict[str, str]
    region: str
    phone: str
    quantity: int
    amount: float
    active: bool
    status: JoinPathMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: JoinPathMetricStatus) -> bool:
        match self.status:
            case JoinPathMetricStatus.REQUESTED:
                return next_ == JoinPathMetricStatus.EXPIRED
            case JoinPathMetricStatus.GRANTED:
                match next_:
                    case JoinPathMetricStatus.REVOKED:
                        return True
                return False
            case JoinPathMetricStatus.REVOKED:
                match next_:
                    case JoinPathMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'join path metric'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.quantity) + float(self.sequence), 2)

    def copy(self) -> JoinPathMetric:
        return JoinPathMetric(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            starts_at=self.starts_at,
            attributes=self.attributes,
            region=self.region,
            phone=self.phone,
            quantity=self.quantity,
            amount=self.amount,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_join_path_metric(code: str, name: str) -> JoinPathMetric:
    """Starts a join path metric in status requested."""
    return JoinPathMetric(
        code=code,
        name=name,
        sequence=0,
        starts_at=0,
        attributes={},
        region="",
        phone="",
        quantity=0,
        amount=0.0,
        active=False,
        status=JoinPathMetricStatus.REQUESTED,
    )


class JoinPathMetricStore(Protocol):
    """Keeps join path metrics by code."""

    def find(self, code: str) -> JoinPathMetric | None: ...

    def save(self, item: JoinPathMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathMetric]: ...


@dataclass
class MemoryJoinPathMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathMetric]
    order: list[str]

    def find(self, code: str) -> JoinPathMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathMetric) -> None:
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

    def list(self) -> list[JoinPathMetric]:
        out: list[JoinPathMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_metric_store() -> JoinPathMetricStore:
    return MemoryJoinPathMetricStore(items={}, order=[])


@dataclass
class CachedJoinPathMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathMetricStore
    entries: dict[str, JoinPathMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathMetric]:
        return self.inner.list()


def new_cached_join_path_metric_store(
    inner: MemoryJoinPathMetricStore,
    ttl: int,
    clock: Clock,
) -> JoinPathMetricStore:
    return CachedJoinPathMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathMetricQuery:
    """Selects join path metrics. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathMetric]) -> list[JoinPathMetric]:
        matched: list[JoinPathMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_metrics(store: JoinPathMetricStore, query: JoinPathMetricQuery) -> list[JoinPathMetric]:
    return query.apply(store.list())


class JoinPathMetricFactor(Protocol):
    """One step of the join path metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathMetric, value: float) -> float: ...


@dataclass
class RoundingJoinPathMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionJoinPathMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: JoinPathMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumJoinPathMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentJoinPathMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathMetricEngine:
    """Runs the join path metric steps in order and keeps a trace of each."""

    steps: list[JoinPathMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: JoinPathMetric) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[JoinPathMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_join_path_metric_engine() -> JoinPathMetricEngine:
    return JoinPathMetricEngine(
        steps=[RoundingJoinPathMetricAdjuster(step=0.25), RegionJoinPathMetricAdjuster(factors={"central": 0.94, "retail": 0.98}), MinimumJoinPathMetricAdjuster(minimum=49.2), PercentJoinPathMetricAdjuster(percent=-19.1)],
        trace=[],
        floor=0.5,
        ceiling=77537.3,
    )


def classify_join_path_metric(score: float) -> str:
    """Names the band a join path metric score falls in."""
    if score < 44.6:
        return "medium"
    if score < 76.2:
        return "ok"
    return "watch"


def join_path_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_join_path_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_join_path_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_dimension_schedules_for_metric(items: list[DimensionSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_join_path_metrics_from_schedule(items: list[DimensionSchedule]) -> list[JoinPathMetric]:
    out: list[JoinPathMetric] = []
    for item in items:
        derived = new_join_path_metric(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_join_path_metric(item: JoinPathMetric) -> float:
    return dimension_schedule_weight(1, True)
