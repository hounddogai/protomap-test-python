"""Lenient metric reservations: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientMetricReservationStatus(StrEnum):
    """Where a lenient metric reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientMetricReservation:
    """One lenient metric reservation, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    quantity: int
    summary: str
    pinned: bool
    ends_at: int
    description: str
    cost: float
    external_ref: str
    status: LenientMetricReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMetricReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientMetricReservationStatus) -> bool:
        match self.status:
            case LenientMetricReservationStatus.IDLE:
                match next_:
                    case LenientMetricReservationStatus.READY | LenientMetricReservationStatus.DRAINING:
                        return True
                return False
            case LenientMetricReservationStatus.WARMING:
                return next_ == LenientMetricReservationStatus.READY
            case LenientMetricReservationStatus.READY:
                match next_:
                    case LenientMetricReservationStatus.STOPPED:
                        return True
                return False
            case LenientMetricReservationStatus.DRAINING:
                match next_:
                    case LenientMetricReservationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMetricReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient metric reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) * self.cost, 2)

    def copy(self) -> LenientMetricReservation:
        return LenientMetricReservation(
            code=self.code,
            label=self.label,
            column=self.column,
            quantity=self.quantity,
            summary=self.summary,
            pinned=self.pinned,
            ends_at=self.ends_at,
            description=self.description,
            cost=self.cost,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_metric_reservation(code: str, label: str) -> LenientMetricReservation:
    """Starts a lenient metric reservation in status idle."""
    return LenientMetricReservation(
        code=code,
        label=label,
        column="",
        quantity=0,
        summary="",
        pinned=False,
        ends_at=0,
        description="",
        cost=0.0,
        external_ref="",
        status=LenientMetricReservationStatus.IDLE,
    )


class LenientMetricReservationStore(Protocol):
    """Keeps lenient metric reservations by code."""

    def find(self, code: str) -> LenientMetricReservation | None: ...

    def save(self, item: LenientMetricReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMetricReservation]: ...


@dataclass
class MemoryLenientMetricReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMetricReservation]
    order: list[str]

    def find(self, code: str) -> LenientMetricReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMetricReservation) -> None:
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

    def list(self) -> list[LenientMetricReservation]:
        out: list[LenientMetricReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_metric_reservation_store() -> LenientMetricReservationStore:
    return MemoryLenientMetricReservationStore(items={}, order=[])


@dataclass
class CachedLenientMetricReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMetricReservationStore
    entries: dict[str, LenientMetricReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMetricReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMetricReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMetricReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMetricReservation]:
        return self.inner.list()


def new_cached_lenient_metric_reservation_store(
    inner: MemoryLenientMetricReservationStore,
    ttl: int,
    clock: Clock,
) -> LenientMetricReservationStore:
    return CachedLenientMetricReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMetricReservationQuery:
    """Selects lenient metric reservations. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMetricReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMetricReservation]) -> list[LenientMetricReservation]:
        matched: list[LenientMetricReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_metric_reservations(
    store: LenientMetricReservationStore,
    query: LenientMetricReservationQuery,
) -> list[LenientMetricReservation]:
    return query.apply(store.list())


class LenientMetricReservationModifier(Protocol):
    """One step of the lenient metric reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientMetricReservation, value: float) -> float: ...


@dataclass
class TieredLenientMetricReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientMetricReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientMetricReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientMetricReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientMetricReservationCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: LenientMetricReservation, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class LabelLenientMetricReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientMetricReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientMetricReservationEngine:
    """Runs the lenient metric reservation steps in order and keeps a trace of each."""

    steps: list[LenientMetricReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientMetricReservation) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientMetricReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_metric_reservation_engine(flags: Registry) -> LenientMetricReservationEngine:
    return LenientMetricReservationEngine(
        steps=[TieredLenientMetricReservationAdjuster(bounds=[3338.0, 4789.0, 6400.0, 6429.0], rates=[1.13, 0.81, 0.85, 1.2]), FlaggedLenientMetricReservationAdjuster(flags=flags, flag="lenient-metric-reservation-weighted", percent=-5.8), LenientMetricReservationCostOffsetAdjuster(weight=1.47), LabelLenientMetricReservationAdjuster(factors={"online": 1.39})],
        trace=[],
        floor=1.2,
        ceiling=59703.5,
    )


def lenient_metric_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_metric_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_lenient_metric_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-metric-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_metric_reservation_code(code: str) -> str:
    """Puts a lenient metric reservation code in its canonical LMR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMR-"):
        return clean
    return f"LMR-{clean.replace(' ', '-')}"
