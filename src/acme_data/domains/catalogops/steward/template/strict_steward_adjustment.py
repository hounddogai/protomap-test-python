"""Strict steward adjustments: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.score.lenient_certification_score import (
    normalize_lenient_certification_score_code,
)
from acme_data.domains.catalogops.certification.score.weighted_certification_draft import WeightedCertificationDraft
from acme_data.domains.catalogops.steward.window.batched_steward_tier import batched_steward_tier_weight
from acme_data.domains.catalogops.steward.window.steward_window import StewardWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StrictStewardAdjustmentStatus(StrEnum):
    """Where a strict steward adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictStewardAdjustment:
    """A strict steward adjustment as the steward team keeps it."""

    code: str
    name: str
    partition: str
    null_ratio: float
    active: bool
    floor_value: float
    capacity: int
    region: str
    channel: str
    status: StrictStewardAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStewardAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictStewardAdjustmentStatus) -> bool:
        match self.status:
            case StrictStewardAdjustmentStatus.IDLE:
                match next_:
                    case StrictStewardAdjustmentStatus.DRAINING:
                        return True
                return False
            case StrictStewardAdjustmentStatus.WARMING:
                return next_ == StrictStewardAdjustmentStatus.DRAINING or next_ == StrictStewardAdjustmentStatus.STOPPED
            case StrictStewardAdjustmentStatus.READY:
                return next_ == StrictStewardAdjustmentStatus.STOPPED
            case StrictStewardAdjustmentStatus.DRAINING:
                return next_ == StrictStewardAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: StrictStewardAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict steward adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(float(self.capacity) - self.floor_value, 2)

    def copy(self) -> StrictStewardAdjustment:
        return StrictStewardAdjustment(
            code=self.code,
            name=self.name,
            partition=self.partition,
            null_ratio=self.null_ratio,
            active=self.active,
            floor_value=self.floor_value,
            capacity=self.capacity,
            region=self.region,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_steward_adjustment(code: str, name: str) -> StrictStewardAdjustment:
    """Starts a strict steward adjustment in status idle."""
    return StrictStewardAdjustment(
        code=code,
        name=name,
        partition="",
        null_ratio=0.0,
        active=False,
        floor_value=0.0,
        capacity=0,
        region="",
        channel="",
        status=StrictStewardAdjustmentStatus.IDLE,
    )


class StrictStewardAdjustmentStore(Protocol):
    """Keeps strict steward adjustments by code."""

    def find(self, code: str) -> StrictStewardAdjustment | None: ...

    def save(self, item: StrictStewardAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictStewardAdjustment]: ...


@dataclass
class MemoryStrictStewardAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictStewardAdjustment]
    order: list[str]

    def find(self, code: str) -> StrictStewardAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictStewardAdjustment) -> None:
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

    def list(self) -> list[StrictStewardAdjustment]:
        out: list[StrictStewardAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_steward_adjustment_store() -> StrictStewardAdjustmentStore:
    return MemoryStrictStewardAdjustmentStore(items={}, order=[])


@dataclass
class CachedStrictStewardAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictStewardAdjustmentStore
    entries: dict[str, StrictStewardAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictStewardAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictStewardAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictStewardAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictStewardAdjustment]:
        return self.inner.list()


def new_cached_strict_steward_adjustment_store(
    inner: MemoryStrictStewardAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> StrictStewardAdjustmentStore:
    return CachedStrictStewardAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictStewardAdjustmentQuery:
    """Selects strict steward adjustments. Empty fields match all."""

    region: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictStewardAdjustment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictStewardAdjustment]) -> list[StrictStewardAdjustment]:
        matched: list[StrictStewardAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_steward_adjustments(
    store: StrictStewardAdjustmentStore,
    query: StrictStewardAdjustmentQuery,
) -> list[StrictStewardAdjustment]:
    return query.apply(store.list())


class StrictStewardAdjustmentModifier(Protocol):
    """One step of the strict steward adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictStewardAdjustment, value: float) -> float: ...


@dataclass
class TieredStrictStewardAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictStewardAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictStewardAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictStewardAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionStrictStewardAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: StrictStewardAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStrictStewardAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictStewardAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStrictStewardAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictStewardAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictStewardAdjustmentCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: StrictStewardAdjustment, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class StrictStewardAdjustmentEngine:
    """Runs the strict steward adjustment steps in order and keeps a trace of each."""

    steps: list[StrictStewardAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictStewardAdjustment) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictStewardAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_steward_adjustment_engine(flags: Registry) -> StrictStewardAdjustmentEngine:
    return StrictStewardAdjustmentEngine(
        steps=[TieredStrictStewardAdjustmentAdjuster(bounds=[1673.0, 5133.0, 9092.0, 9231.0], rates=[0.97, 0.99, 0.9, 1.1]), FlaggedStrictStewardAdjustmentAdjuster(flags=flags, flag="strict-steward-adjustment-capped", percent=-2.5), RegionStrictStewardAdjustmentAdjuster(factors={"south": 1.29, "retail": 1.0}), RoundingStrictStewardAdjustmentAdjuster(step=0.25), PercentStrictStewardAdjustmentAdjuster(percent=-19.4), StrictStewardAdjustmentCapacityOffsetAdjuster(weight=0.05)],
        trace=[],
        floor=0.2,
        ceiling=41690.2,
    )


@dataclass
class StrictStewardAdjustmentView:
    """How screens and exports show a strict steward adjustment."""

    code: str
    name_text: str
    partition: str
    null_ratio: str
    active: str
    floor_value_text: str
    capacity_text: str
    region: str
    channel_text: str
    status_label: str


def to_strict_steward_adjustment_view(item: StrictStewardAdjustment) -> StrictStewardAdjustmentView:
    return StrictStewardAdjustmentView(
        code=item.code,
        name_text=truncate(item.name, 80),
        partition=item.partition,
        null_ratio=format(item.null_ratio, ".2f"),
        active=f"{item.active}",
        floor_value_text=format(item.floor_value, ".2f"),
        capacity_text=str(item.capacity),
        region=item.region,
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_strict_steward_adjustment_views(items: list[StrictStewardAdjustment]) -> list[StrictStewardAdjustmentView]:
    views: list[StrictStewardAdjustmentView] = []
    for item in items:
        views.append(to_strict_steward_adjustment_view(item))
    return views


def sum_strict_steward_adjustment_view(view: StrictStewardAdjustmentView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_floor_value = float(view.floor_value_text)
    parsed_capacity = int(view.capacity_text)
    return parsed_null_ratio + parsed_floor_value + float(parsed_capacity)


def strict_steward_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_steward_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_steward_windows_for_adjustment(items: list[StewardWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_strict_steward_adjustments_from_window(items: list[StewardWindow]) -> list[StrictStewardAdjustment]:
    out: list[StrictStewardAdjustment] = []
    for item in items:
        derived = new_strict_steward_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_strict_steward_adjustment(item: StrictStewardAdjustment) -> float:
    return batched_steward_tier_weight(4, True)


def summarize_weighted_certification_drafts_for_adjustment(
    items: list[WeightedCertificationDraft],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_strict_steward_adjustments_from_draft(
    items: list[WeightedCertificationDraft],
) -> list[StrictStewardAdjustment]:
    out: list[StrictStewardAdjustment] = []
    for item in items:
        derived = new_strict_steward_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_strict_steward_adjustment(item: StrictStewardAdjustment) -> str:
    return normalize_lenient_certification_score_code(item.code)
