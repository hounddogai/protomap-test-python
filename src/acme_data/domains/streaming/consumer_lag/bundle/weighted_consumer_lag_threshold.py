"""Weighted consumer lag thresholds: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class WeightedConsumerLagThresholdStatus(StrEnum):
    """Where a weighted consumer lag threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedConsumerLagThreshold:
    """A weighted consumer lag threshold as the consumer lag team keeps it."""

    code: str
    label: str
    reviewer: str
    unit: str
    weight: float
    attempts: int
    source: str
    score: float
    locale: str
    external_ref: str
    status: WeightedConsumerLagThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsumerLagThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsumerLagThresholdStatus) -> bool:
        match self.status:
            case WeightedConsumerLagThresholdStatus.IDLE:
                match next_:
                    case WeightedConsumerLagThresholdStatus.READY | WeightedConsumerLagThresholdStatus.STOPPED:
                        return True
                return False
            case WeightedConsumerLagThresholdStatus.WARMING:
                match next_:
                    case WeightedConsumerLagThresholdStatus.DRAINING:
                        return True
                return False
            case WeightedConsumerLagThresholdStatus.READY:
                return next_ == WeightedConsumerLagThresholdStatus.DRAINING
            case WeightedConsumerLagThresholdStatus.DRAINING:
                match next_:
                    case WeightedConsumerLagThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedConsumerLagThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consumer lag threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted consumer lag threshold'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.attempts) + self.weight, 2)

    def copy(self) -> WeightedConsumerLagThreshold:
        return WeightedConsumerLagThreshold(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            unit=self.unit,
            weight=self.weight,
            attempts=self.attempts,
            source=self.source,
            score=self.score,
            locale=self.locale,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_consumer_lag_threshold(code: str, label: str) -> WeightedConsumerLagThreshold:
    """Starts a weighted consumer lag threshold in status idle."""
    return WeightedConsumerLagThreshold(
        code=code,
        label=label,
        reviewer="",
        unit="",
        weight=0.0,
        attempts=0,
        source="",
        score=0.0,
        locale="",
        external_ref="",
        status=WeightedConsumerLagThresholdStatus.IDLE,
    )


class WeightedConsumerLagThresholdStore(Protocol):
    """Keeps weighted consumer lag thresholds by code."""

    def find(self, code: str) -> WeightedConsumerLagThreshold | None: ...

    def save(self, item: WeightedConsumerLagThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConsumerLagThreshold]: ...


@dataclass
class MemoryWeightedConsumerLagThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConsumerLagThreshold]
    order: list[str]

    def find(self, code: str) -> WeightedConsumerLagThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConsumerLagThreshold) -> None:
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

    def list(self) -> list[WeightedConsumerLagThreshold]:
        out: list[WeightedConsumerLagThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_consumer_lag_threshold_store() -> WeightedConsumerLagThresholdStore:
    return MemoryWeightedConsumerLagThresholdStore(items={}, order=[])


@dataclass
class CachedWeightedConsumerLagThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConsumerLagThresholdStore
    entries: dict[str, WeightedConsumerLagThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConsumerLagThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConsumerLagThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConsumerLagThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConsumerLagThreshold]:
        return self.inner.list()


def new_cached_weighted_consumer_lag_threshold_store(
    inner: MemoryWeightedConsumerLagThresholdStore,
    ttl: int,
    clock: Clock,
) -> WeightedConsumerLagThresholdStore:
    return CachedWeightedConsumerLagThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConsumerLagThresholdQuery:
    """Selects weighted consumer lag thresholds. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConsumerLagThreshold) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConsumerLagThreshold]) -> list[WeightedConsumerLagThreshold]:
        matched: list[WeightedConsumerLagThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_consumer_lag_thresholds(
    store: WeightedConsumerLagThresholdStore,
    query: WeightedConsumerLagThresholdQuery,
) -> list[WeightedConsumerLagThreshold]:
    return query.apply(store.list())


class WeightedConsumerLagThresholdModifier(Protocol):
    """One step of the weighted consumer lag threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsumerLagThreshold, value: float) -> float: ...


@dataclass
class FlaggedWeightedConsumerLagThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConsumerLagThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedConsumerLagThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedConsumerLagThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentWeightedConsumerLagThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedConsumerLagThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitWeightedConsumerLagThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: WeightedConsumerLagThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedConsumerLagThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedConsumerLagThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWeightedConsumerLagThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConsumerLagThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedConsumerLagThresholdEngine:
    """Runs the weighted consumer lag threshold steps in order and keeps a trace of each."""

    steps: list[WeightedConsumerLagThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedConsumerLagThreshold) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedConsumerLagThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_consumer_lag_threshold_engine(flags: Registry) -> WeightedConsumerLagThresholdEngine:
    return WeightedConsumerLagThresholdEngine(
        steps=[FlaggedWeightedConsumerLagThresholdAdjuster(flags=flags, flag="weighted-consumer-lag-threshold-legacy", percent=7.7), TieredWeightedConsumerLagThresholdAdjuster(bounds=[2928.0, 5606.0, 6789.0], rates=[1.04, 0.98, 0.91]), PercentWeightedConsumerLagThresholdAdjuster(percent=-3.3), UnitWeightedConsumerLagThresholdAdjuster(factors={"retail": 0.88, "south": 1.34, "north": 0.86}), RoundingWeightedConsumerLagThresholdAdjuster(step=0.05), MinimumWeightedConsumerLagThresholdAdjuster(minimum=5.2)],
        trace=[],
        floor=0.4,
        ceiling=29840.1,
    )


@dataclass
class WeightedConsumerLagThresholdView:
    """How screens and exports show a weighted consumer lag threshold."""

    code: str
    label: str
    reviewer: str
    unit: str
    weight_text: str
    attempts: str
    source_text: str
    score: str
    locale: str
    external_ref: str
    status_label: str


def to_weighted_consumer_lag_threshold_view(item: WeightedConsumerLagThreshold) -> WeightedConsumerLagThresholdView:
    return WeightedConsumerLagThresholdView(
        code=truncate(item.code, 40),
        label=item.label,
        reviewer=item.reviewer,
        unit=item.unit,
        weight_text=format(item.weight, ".2f"),
        attempts=str(item.attempts),
        source_text=item.source,
        score=format(item.score, ".2f"),
        locale=truncate(item.locale, 120),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consumer_lag_threshold_views(
    items: list[WeightedConsumerLagThreshold],
) -> list[WeightedConsumerLagThresholdView]:
    views: list[WeightedConsumerLagThresholdView] = []
    for item in items:
        views.append(to_weighted_consumer_lag_threshold_view(item))
    return views


def sum_weighted_consumer_lag_threshold_view(view: WeightedConsumerLagThresholdView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_attempts = int(view.attempts)
    parsed_score = float(view.score)
    return parsed_weight + float(parsed_attempts) + parsed_score


def weighted_consumer_lag_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_weighted_consumer_lag_threshold_code(code: str) -> str:
    """Puts a weighted consumer lag threshold code in its canonical WCLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCLT-"):
        return clean
    return f"WCLT-{clean.replace(' ', '-')}"
