"""Steward slots: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.notice.batched_classification_preference import (
    BatchedClassificationPreference,
    normalize_batched_classification_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class StewardSlotStatus(StrEnum):
    """Where a steward slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StewardSlot:
    """The record of a steward slot and its current status."""

    code: str
    label: str
    name: str
    region: str
    grace_days: int
    approved: bool
    watermark: int
    external_ref: str
    category: str
    score: float
    attributes: dict[str, str]
    status: StewardSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StewardSlotStatus) -> bool:
        match self.status:
            case StewardSlotStatus.DRAFT:
                return next_ == StewardSlotStatus.PENDING or next_ == StewardSlotStatus.SUSPENDED
            case StewardSlotStatus.PENDING:
                match next_:
                    case StewardSlotStatus.ACTIVE | StewardSlotStatus.SUSPENDED:
                        return True
                return False
            case StewardSlotStatus.ACTIVE:
                match next_:
                    case StewardSlotStatus.SUSPENDED | StewardSlotStatus.CLOSED:
                        return True
                return False
            case StewardSlotStatus.SUSPENDED:
                return next_ == StewardSlotStatus.CLOSED
        return False

    def move_to(self, next_: StewardSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'steward slot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.score - float(self.grace_days), 2)

    def copy(self) -> StewardSlot:
        return StewardSlot(
            code=self.code,
            label=self.label,
            name=self.name,
            region=self.region,
            grace_days=self.grace_days,
            approved=self.approved,
            watermark=self.watermark,
            external_ref=self.external_ref,
            category=self.category,
            score=self.score,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_steward_slot(code: str, label: str) -> StewardSlot:
    """Starts a steward slot in status draft."""
    return StewardSlot(
        code=code,
        label=label,
        name="",
        region="",
        grace_days=0,
        approved=False,
        watermark=0,
        external_ref="",
        category="",
        score=0.0,
        attributes={},
        status=StewardSlotStatus.DRAFT,
    )


class StewardSlotStore(Protocol):
    """Keeps steward slots by code."""

    def find(self, code: str) -> StewardSlot | None: ...

    def save(self, item: StewardSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardSlot]: ...


@dataclass
class MemoryStewardSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardSlot]
    order: list[str]

    def find(self, code: str) -> StewardSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardSlot) -> None:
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

    def list(self) -> list[StewardSlot]:
        out: list[StewardSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_slot_store() -> StewardSlotStore:
    return MemoryStewardSlotStore(items={}, order=[])


@dataclass
class CachedStewardSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardSlotStore
    entries: dict[str, StewardSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardSlot]:
        return self.inner.list()


def new_cached_steward_slot_store(inner: MemoryStewardSlotStore, ttl: int, clock: Clock) -> StewardSlotStore:
    return CachedStewardSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardSlotQuery:
    """Selects steward slots. Empty fields match all."""

    region: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardSlot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardSlot]) -> list[StewardSlot]:
        matched: list[StewardSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_slots(store: StewardSlotStore, query: StewardSlotQuery) -> list[StewardSlot]:
    return query.apply(store.list())


class StewardSlotAdjuster(Protocol):
    """One step of the steward slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardSlot, value: float) -> float: ...


@dataclass
class CapStewardSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionStewardSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: StewardSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardSlotScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: StewardSlot, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentStewardSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStewardSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StewardSlotEngine:
    """Runs the steward slot steps in order and keeps a trace of each."""

    steps: list[StewardSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardSlot) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_slot_engine() -> StewardSlotEngine:
    return StewardSlotEngine(
        steps=[CapStewardSlotAdjuster(cap=7279.0), RegionStewardSlotAdjuster(factors={"south": 1.35, "online": 1.01, "central": 0.88}), StewardSlotScoreOffsetAdjuster(weight=1.13), PercentStewardSlotAdjuster(percent=23.2), MinimumStewardSlotAdjuster(minimum=21.8)],
        trace=[],
        floor=2.1,
        ceiling=29344.4,
    )


def classify_steward_slot(score: float) -> str:
    """Names the band a steward slot score falls in."""
    if score < 25.7:
        return "ok"
    if score < 36.0:
        return "minimal"
    if score < 62.0:
        return "critical"
    return "high"


def steward_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17991.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17991.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_classification_preferences_for_slot(
    items: list[BatchedClassificationPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_steward_slots_from_preference(items: list[BatchedClassificationPreference]) -> list[StewardSlot]:
    out: list[StewardSlot] = []
    for item in items:
        derived = new_steward_slot(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_steward_slot(item: StewardSlot) -> str:
    return normalize_batched_classification_preference_code(item.code)
