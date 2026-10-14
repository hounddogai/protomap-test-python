"""Steward reservations: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StewardReservationStatus(StrEnum):
    """Where a steward reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StewardReservation:
    """The record of a steward reservation and its current status."""

    code: str
    title: str
    visible: bool
    timezone: str
    freshness_hours: int
    maximum: float
    batch_size: int
    owner_id: str
    summary: str
    priority: int
    status: StewardReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StewardReservationStatus) -> bool:
        match self.status:
            case StewardReservationStatus.IDLE:
                match next_:
                    case StewardReservationStatus.DRAINING | StewardReservationStatus.STOPPED:
                        return True
                return False
            case StewardReservationStatus.WARMING:
                return next_ == StewardReservationStatus.READY
            case StewardReservationStatus.READY:
                return next_ == StewardReservationStatus.DRAINING
            case StewardReservationStatus.DRAINING:
                match next_:
                    case StewardReservationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(float(self.priority) - self.maximum, 2)

    def copy(self) -> StewardReservation:
        return StewardReservation(
            code=self.code,
            title=self.title,
            visible=self.visible,
            timezone=self.timezone,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            batch_size=self.batch_size,
            owner_id=self.owner_id,
            summary=self.summary,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_steward_reservation(code: str, title: str) -> StewardReservation:
    """Starts a steward reservation in status idle."""
    return StewardReservation(
        code=code,
        title=title,
        visible=False,
        timezone="",
        freshness_hours=0,
        maximum=0.0,
        batch_size=0,
        owner_id="",
        summary="",
        priority=0,
        status=StewardReservationStatus.IDLE,
    )


class StewardReservationStore(Protocol):
    """Keeps steward reservations by code."""

    def find(self, code: str) -> StewardReservation | None: ...

    def save(self, item: StewardReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardReservation]: ...


@dataclass
class MemoryStewardReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardReservation]
    order: list[str]

    def find(self, code: str) -> StewardReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardReservation) -> None:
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

    def list(self) -> list[StewardReservation]:
        out: list[StewardReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_reservation_store() -> StewardReservationStore:
    return MemoryStewardReservationStore(items={}, order=[])


@dataclass
class CachedStewardReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardReservationStore
    entries: dict[str, StewardReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardReservation]:
        return self.inner.list()


def new_cached_steward_reservation_store(
    inner: MemoryStewardReservationStore,
    ttl: int,
    clock: Clock,
) -> StewardReservationStore:
    return CachedStewardReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StewardReservationQuery:
    """Selects steward reservations. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardReservation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardReservation]) -> list[StewardReservation]:
        matched: list[StewardReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_reservations(
    store: StewardReservationStore,
    query: StewardReservationQuery,
) -> list[StewardReservation]:
    return query.apply(store.list())


class StewardReservationAdjuster(Protocol):
    """One step of the steward reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardReservation, value: float) -> float: ...


@dataclass
class MinimumStewardReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStewardReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStewardReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardReservationEngine:
    """Runs the steward reservation steps in order and keeps a trace of each."""

    steps: list[StewardReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StewardReservation) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[StewardReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_steward_reservation_engine() -> StewardReservationEngine:
    return StewardReservationEngine(
        steps=[MinimumStewardReservationAdjuster(minimum=47.5), PercentStewardReservationAdjuster(percent=-22.3), RoundingStewardReservationAdjuster(step=5.0)],
        trace=[],
        floor=2.1,
        ceiling=82264.5,
    )


def normalize_steward_reservation_code(code: str) -> str:
    """Puts a steward reservation code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def steward_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
