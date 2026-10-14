"""Mapping reservations: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.reservation.regional_backfill_reservation import (
    RegionalBackfillReservation,
    regional_backfill_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MappingReservationStatus(StrEnum):
    """Where a mapping reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MappingReservation:
    """One mapping reservation, with what the planners need to act on it."""

    code: str
    title: str
    weight: float
    timezone: str
    score: float
    owner_id: str
    updated_at: int
    pinned: bool
    status: MappingReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MappingReservationStatus) -> bool:
        match self.status:
            case MappingReservationStatus.REQUESTED:
                return next_ == MappingReservationStatus.EXPIRED
            case MappingReservationStatus.GRANTED:
                match next_:
                    case MappingReservationStatus.REVOKED | MappingReservationStatus.EXPIRED:
                        return True
                return False
            case MappingReservationStatus.REVOKED:
                return next_ == MappingReservationStatus.EXPIRED
        return False

    def move_to(self, next_: MappingReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.weight - self.score, 2)

    def copy(self) -> MappingReservation:
        return MappingReservation(
            code=self.code,
            title=self.title,
            weight=self.weight,
            timezone=self.timezone,
            score=self.score,
            owner_id=self.owner_id,
            updated_at=self.updated_at,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_mapping_reservation(code: str, title: str) -> MappingReservation:
    """Starts a mapping reservation in status requested."""
    return MappingReservation(
        code=code,
        title=title,
        weight=0.0,
        timezone="",
        score=0.0,
        owner_id="",
        updated_at=0,
        pinned=False,
        status=MappingReservationStatus.REQUESTED,
    )


class MappingReservationStore(Protocol):
    """Keeps mapping reservations by code."""

    def find(self, code: str) -> MappingReservation | None: ...

    def save(self, item: MappingReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingReservation]: ...


@dataclass
class MemoryMappingReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingReservation]
    order: list[str]

    def find(self, code: str) -> MappingReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingReservation) -> None:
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

    def list(self) -> list[MappingReservation]:
        out: list[MappingReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_reservation_store() -> MappingReservationStore:
    return MemoryMappingReservationStore(items={}, order=[])


@dataclass
class CachedMappingReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingReservationStore
    entries: dict[str, MappingReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingReservation]:
        return self.inner.list()


def new_cached_mapping_reservation_store(
    inner: MemoryMappingReservationStore,
    ttl: int,
    clock: Clock,
) -> MappingReservationStore:
    return CachedMappingReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MappingReservationQuery:
    """Selects mapping reservations. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingReservation]) -> list[MappingReservation]:
        matched: list[MappingReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_reservations(
    store: MappingReservationStore,
    query: MappingReservationQuery,
) -> list[MappingReservation]:
    return query.apply(store.list())


class MappingReservationAdjuster(Protocol):
    """One step of the mapping reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingReservation, value: float) -> float: ...


@dataclass
class MinimumMappingReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MappingReservationWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: MappingReservation, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class RoundingMappingReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMappingReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentMappingReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleMappingReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: MappingReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MappingReservationEngine:
    """Runs the mapping reservation steps in order and keeps a trace of each."""

    steps: list[MappingReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MappingReservation) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[MappingReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_mapping_reservation_engine() -> MappingReservationEngine:
    return MappingReservationEngine(
        steps=[MinimumMappingReservationAdjuster(minimum=44.0), MappingReservationWeightOffsetAdjuster(weight=0.69), RoundingMappingReservationAdjuster(step=0.5), TieredMappingReservationAdjuster(bounds=[3686.0, 4323.0, 8648.0, 9778.0], rates=[1.04, 1.18, 0.95, 0.83]), PercentMappingReservationAdjuster(percent=-14.9), TitleMappingReservationAdjuster(factors={"north": 0.83})],
        trace=[],
        floor=0.9,
        ceiling=8498.1,
    )


def probe_mapping_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def mapping_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def summarize_regional_backfill_reservations_for_reservation(
    items: list[RegionalBackfillReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_mapping_reservations_from_reservation(
    items: list[RegionalBackfillReservation],
) -> list[MappingReservation]:
    out: list[MappingReservation] = []
    for item in items:
        derived = new_mapping_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_mapping_reservation(item: MappingReservation) -> str:
    return regional_backfill_reservation_bucket(item.projected_load())
