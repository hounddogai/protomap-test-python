"""Tiered measure slots: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_entry.legacy_join_path_score import (
    LegacyJoinPathScore,
    legacy_join_path_score_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TieredMeasureSlotStatus(StrEnum):
    """Where a tiered measure slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredMeasureSlot:
    """One tiered measure slot, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    model_id: str
    timezone: str
    accuracy: float
    checksum: str
    status: TieredMeasureSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMeasureSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredMeasureSlotStatus) -> bool:
        match self.status:
            case TieredMeasureSlotStatus.IDLE:
                match next_:
                    case TieredMeasureSlotStatus.READY:
                        return True
                return False
            case TieredMeasureSlotStatus.WARMING:
                match next_:
                    case TieredMeasureSlotStatus.READY:
                        return True
                return False
            case TieredMeasureSlotStatus.READY:
                match next_:
                    case TieredMeasureSlotStatus.STOPPED:
                        return True
                return False
            case TieredMeasureSlotStatus.DRAINING:
                return next_ == TieredMeasureSlotStatus.STOPPED
        return False

    def move_to(self, next_: TieredMeasureSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered measure slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered measure slot'} {self.code}"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> TieredMeasureSlot:
        return TieredMeasureSlot(
            code=self.code,
            label=self.label,
            phone=self.phone,
            model_id=self.model_id,
            timezone=self.timezone,
            accuracy=self.accuracy,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_measure_slot(code: str, label: str) -> TieredMeasureSlot:
    """Starts a tiered measure slot in status idle."""
    return TieredMeasureSlot(
        code=code,
        label=label,
        phone="",
        model_id="",
        timezone="",
        accuracy=0.0,
        checksum="",
        status=TieredMeasureSlotStatus.IDLE,
    )


class TieredMeasureSlotStore(Protocol):
    """Keeps tiered measure slots by code."""

    def find(self, code: str) -> TieredMeasureSlot | None: ...

    def save(self, item: TieredMeasureSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMeasureSlot]: ...


@dataclass
class MemoryTieredMeasureSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMeasureSlot]
    order: list[str]

    def find(self, code: str) -> TieredMeasureSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMeasureSlot) -> None:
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

    def list(self) -> list[TieredMeasureSlot]:
        out: list[TieredMeasureSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_measure_slot_store() -> TieredMeasureSlotStore:
    return MemoryTieredMeasureSlotStore(items={}, order=[])


@dataclass
class CachedTieredMeasureSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMeasureSlotStore
    entries: dict[str, TieredMeasureSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMeasureSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMeasureSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMeasureSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMeasureSlot]:
        return self.inner.list()


def new_cached_tiered_measure_slot_store(
    inner: MemoryTieredMeasureSlotStore,
    ttl: int,
    clock: Clock,
) -> TieredMeasureSlotStore:
    return CachedTieredMeasureSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredMeasureSlotQuery:
    """Selects tiered measure slots. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMeasureSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMeasureSlot]) -> list[TieredMeasureSlot]:
        matched: list[TieredMeasureSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_measure_slots(
    store: TieredMeasureSlotStore,
    query: TieredMeasureSlotQuery,
) -> list[TieredMeasureSlot]:
    return query.apply(store.list())


class TieredMeasureSlotStep(Protocol):
    """One step of the tiered measure slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMeasureSlot, value: float) -> float: ...


@dataclass
class LabelTieredMeasureSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredMeasureSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTieredMeasureSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredMeasureSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredMeasureSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredMeasureSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredMeasureSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredMeasureSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredMeasureSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMeasureSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMeasureSlotEngine:
    """Runs the tiered measure slot steps in order and keeps a trace of each."""

    steps: list[TieredMeasureSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredMeasureSlot) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[TieredMeasureSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_measure_slot_engine() -> TieredMeasureSlotEngine:
    return TieredMeasureSlotEngine(
        steps=[LabelTieredMeasureSlotAdjuster(factors={"central": 0.71, "west": 0.93, "retail": 0.72}), RoundingTieredMeasureSlotAdjuster(step=0.5), TieredTieredMeasureSlotAdjuster(bounds=[4975.0, 9923.0], rates=[1.06, 1.03]), CapTieredMeasureSlotAdjuster(cap=26056.0), PercentTieredMeasureSlotAdjuster(percent=14.3)],
        trace=[],
        floor=4.1,
        ceiling=46803.9,
    )


def tiered_measure_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def tiered_measure_slot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_tiered_measure_slot(score: float) -> str:
    """Names the band a tiered measure slot score falls in."""
    if score < 71.3:
        return "elevated"
    if score < 76.1:
        return "critical"
    if score < 80.8:
        return "medium"
    if score < 88.0:
        return "watch"
    return "minimal"


def summarize_legacy_join_path_scores_for_slot(items: list[LegacyJoinPathScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_tiered_measure_slots_from_score(items: list[LegacyJoinPathScore]) -> list[TieredMeasureSlot]:
    out: list[TieredMeasureSlot] = []
    for item in items:
        derived = new_tiered_measure_slot(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_tiered_measure_slot(item: TieredMeasureSlot) -> str:
    return legacy_join_path_score_bucket(item.measured_value())
