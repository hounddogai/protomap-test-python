"""Seasonal guardrail reservations: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class SeasonalGuardrailReservationStatus(StrEnum):
    """Where a seasonal guardrail reservation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalGuardrailReservation:
    """One seasonal guardrail reservation, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    active: bool
    grace_days: int
    name: str
    title: str
    external_ref: str
    status: SeasonalGuardrailReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalGuardrailReservationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalGuardrailReservationStatus) -> bool:
        match self.status:
            case SeasonalGuardrailReservationStatus.PLANNED:
                return next_ == SeasonalGuardrailReservationStatus.COMPLETED
            case SeasonalGuardrailReservationStatus.SCHEDULED:
                return next_ == SeasonalGuardrailReservationStatus.IN_PROGRESS or next_ == SeasonalGuardrailReservationStatus.COMPLETED
            case SeasonalGuardrailReservationStatus.IN_PROGRESS:
                match next_:
                    case SeasonalGuardrailReservationStatus.COMPLETED:
                        return True
                return False
            case SeasonalGuardrailReservationStatus.COMPLETED:
                return next_ == SeasonalGuardrailReservationStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalGuardrailReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal guardrail reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal guardrail reservation'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> SeasonalGuardrailReservation:
        return SeasonalGuardrailReservation(
            code=self.code,
            label=self.label,
            column=self.column,
            active=self.active,
            grace_days=self.grace_days,
            name=self.name,
            title=self.title,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_guardrail_reservation(code: str, label: str) -> SeasonalGuardrailReservation:
    """Starts a seasonal guardrail reservation in status planned."""
    return SeasonalGuardrailReservation(
        code=code,
        label=label,
        column="",
        active=False,
        grace_days=0,
        name="",
        title="",
        external_ref="",
        status=SeasonalGuardrailReservationStatus.PLANNED,
    )


class SeasonalGuardrailReservationStore(Protocol):
    """Keeps seasonal guardrail reservations by code."""

    def find(self, code: str) -> SeasonalGuardrailReservation | None: ...

    def save(self, item: SeasonalGuardrailReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalGuardrailReservation]: ...


@dataclass
class MemorySeasonalGuardrailReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalGuardrailReservation]
    order: list[str]

    def find(self, code: str) -> SeasonalGuardrailReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalGuardrailReservation) -> None:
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

    def list(self) -> list[SeasonalGuardrailReservation]:
        out: list[SeasonalGuardrailReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_guardrail_reservation_store() -> SeasonalGuardrailReservationStore:
    return MemorySeasonalGuardrailReservationStore(items={}, order=[])


@dataclass
class CachedSeasonalGuardrailReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalGuardrailReservationStore
    entries: dict[str, SeasonalGuardrailReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalGuardrailReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalGuardrailReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalGuardrailReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalGuardrailReservation]:
        return self.inner.list()


def new_cached_seasonal_guardrail_reservation_store(
    inner: MemorySeasonalGuardrailReservationStore,
    ttl: int,
    clock: Clock,
) -> SeasonalGuardrailReservationStore:
    return CachedSeasonalGuardrailReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalGuardrailReservationQuery:
    """Selects seasonal guardrail reservations. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalGuardrailReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalGuardrailReservation]) -> list[SeasonalGuardrailReservation]:
        matched: list[SeasonalGuardrailReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_guardrail_reservations(
    store: SeasonalGuardrailReservationStore,
    query: SeasonalGuardrailReservationQuery,
) -> list[SeasonalGuardrailReservation]:
    return query.apply(store.list())


class SeasonalGuardrailReservationFactor(Protocol):
    """One step of the seasonal guardrail reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalGuardrailReservation, value: float) -> float: ...


@dataclass
class TieredSeasonalGuardrailReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalGuardrailReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalGuardrailReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalGuardrailReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentSeasonalGuardrailReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalGuardrailReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSeasonalGuardrailReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalGuardrailReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalGuardrailReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalGuardrailReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalGuardrailReservationEngine:
    """Runs the seasonal guardrail reservation steps in order and keeps a trace of each."""

    steps: list[SeasonalGuardrailReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalGuardrailReservation) -> float:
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

    def evaluate_all(self, items: list[SeasonalGuardrailReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_guardrail_reservation_engine() -> SeasonalGuardrailReservationEngine:
    return SeasonalGuardrailReservationEngine(
        steps=[TieredSeasonalGuardrailReservationAdjuster(bounds=[943.0, 2265.0, 4717.0, 6706.0], rates=[0.98, 0.94, 1.09, 1.16]), RoundingSeasonalGuardrailReservationAdjuster(step=0.1), PercentSeasonalGuardrailReservationAdjuster(percent=8.5), LabelSeasonalGuardrailReservationAdjuster(factors={"south": 0.97}), CapSeasonalGuardrailReservationAdjuster(cap=932.0)],
        trace=[],
        floor=3.2,
        ceiling=91001.1,
    )


@dataclass
class SeasonalGuardrailReservationView:
    """How screens and exports show a seasonal guardrail reservation."""

    code: str
    label: str
    column: str
    active: str
    grace_days: str
    name_text: str
    title: str
    external_ref: str
    status_label: str


def to_seasonal_guardrail_reservation_view(item: SeasonalGuardrailReservation) -> SeasonalGuardrailReservationView:
    return SeasonalGuardrailReservationView(
        code=item.code,
        label=item.label,
        column=truncate(item.column, 40),
        active=f"{item.active}",
        grace_days=str(item.grace_days),
        name_text=truncate(item.name, 40),
        title=truncate(item.title, 80),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_guardrail_reservation_views(
    items: list[SeasonalGuardrailReservation],
) -> list[SeasonalGuardrailReservationView]:
    views: list[SeasonalGuardrailReservationView] = []
    for item in items:
        views.append(to_seasonal_guardrail_reservation_view(item))
    return views


def sum_seasonal_guardrail_reservation_view(view: SeasonalGuardrailReservationView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


def seasonal_guardrail_reservation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def seasonal_guardrail_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
