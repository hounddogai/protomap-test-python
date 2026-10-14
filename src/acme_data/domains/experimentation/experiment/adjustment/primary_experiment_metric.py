"""Primary experiment metrics: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryExperimentMetricStatus(StrEnum):
    """Where a primary experiment metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryExperimentMetric:
    """One primary experiment metric, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    visible: bool
    expires_at: int
    pinned: bool
    ends_at: int
    status: PrimaryExperimentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExperimentMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExperimentMetricStatus) -> bool:
        match self.status:
            case PrimaryExperimentMetricStatus.REQUESTED:
                return next_ == PrimaryExperimentMetricStatus.GRANTED
            case PrimaryExperimentMetricStatus.GRANTED:
                return next_ == PrimaryExperimentMetricStatus.REVOKED or next_ == PrimaryExperimentMetricStatus.EXPIRED
            case PrimaryExperimentMetricStatus.REVOKED:
                match next_:
                    case PrimaryExperimentMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExperimentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary experiment metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) + float(self.expires_at), 2)

    def copy(self) -> PrimaryExperimentMetric:
        return PrimaryExperimentMetric(
            code=self.code,
            name=self.name,
            category=self.category,
            visible=self.visible,
            expires_at=self.expires_at,
            pinned=self.pinned,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_experiment_metric(code: str, name: str) -> PrimaryExperimentMetric:
    """Starts a primary experiment metric in status requested."""
    return PrimaryExperimentMetric(
        code=code,
        name=name,
        category="",
        visible=False,
        expires_at=0,
        pinned=False,
        ends_at=0,
        status=PrimaryExperimentMetricStatus.REQUESTED,
    )


class PrimaryExperimentMetricStore(Protocol):
    """Keeps primary experiment metrics by code."""

    def find(self, code: str) -> PrimaryExperimentMetric | None: ...

    def save(self, item: PrimaryExperimentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExperimentMetric]: ...


@dataclass
class MemoryPrimaryExperimentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExperimentMetric]
    order: list[str]

    def find(self, code: str) -> PrimaryExperimentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExperimentMetric) -> None:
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

    def list(self) -> list[PrimaryExperimentMetric]:
        out: list[PrimaryExperimentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_experiment_metric_store() -> PrimaryExperimentMetricStore:
    return MemoryPrimaryExperimentMetricStore(items={}, order=[])


@dataclass
class CachedPrimaryExperimentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExperimentMetricStore
    entries: dict[str, PrimaryExperimentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExperimentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExperimentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExperimentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExperimentMetric]:
        return self.inner.list()


def new_cached_primary_experiment_metric_store(
    inner: MemoryPrimaryExperimentMetricStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExperimentMetricStore:
    return CachedPrimaryExperimentMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExperimentMetricQuery:
    """Selects primary experiment metrics. Empty fields match all."""

    category: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExperimentMetric) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExperimentMetric]) -> list[PrimaryExperimentMetric]:
        matched: list[PrimaryExperimentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_experiment_metrics(
    store: PrimaryExperimentMetricStore,
    query: PrimaryExperimentMetricQuery,
) -> list[PrimaryExperimentMetric]:
    return query.apply(store.list())


class PrimaryExperimentMetricModifier(Protocol):
    """One step of the primary experiment metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryExperimentMetric, value: float) -> float: ...


@dataclass
class FlaggedPrimaryExperimentMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryExperimentMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryExperimentMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryExperimentMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPrimaryExperimentMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryExperimentMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryExperimentMetricEngine:
    """Runs the primary experiment metric steps in order and keeps a trace of each."""

    steps: list[PrimaryExperimentMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryExperimentMetric) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[PrimaryExperimentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_experiment_metric_engine(flags: Registry) -> PrimaryExperimentMetricEngine:
    return PrimaryExperimentMetricEngine(
        steps=[FlaggedPrimaryExperimentMetricAdjuster(flags=flags, flag="primary-experiment-metric-strict", percent=3.5), TieredPrimaryExperimentMetricAdjuster(bounds=[5536.0, 6794.0], rates=[0.94, 0.9]), MinimumPrimaryExperimentMetricAdjuster(minimum=37.6)],
        trace=[],
        floor=1.5,
        ceiling=70132.6,
    )


def primary_experiment_metric_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_primary_experiment_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_experiment_metric(score: float) -> str:
    """Names the band a primary experiment metric score falls in."""
    if score < 60.1:
        return "ok"
    if score < 88.5:
        return "watch"
    return "minimal"
