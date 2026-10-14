"""Regional view reservations: the record, its stores, calculation, views, and policies."""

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
from acme_data.kit.text import normalize, truncate


class RegionalViewReservationStatus(StrEnum):
    """Where a regional view reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalViewReservation:
    """One regional view reservation, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    sequence: int
    budget: float
    ends_at: int
    category: str
    discount: float
    created_at: int
    maximum: float
    unit: str
    status: RegionalViewReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalViewReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalViewReservationStatus) -> bool:
        match self.status:
            case RegionalViewReservationStatus.NEW:
                return next_ == RegionalViewReservationStatus.RUNNING or next_ == RegionalViewReservationStatus.FAILED
            case RegionalViewReservationStatus.QUEUED:
                match next_:
                    case RegionalViewReservationStatus.FAILED:
                        return True
                return False
            case RegionalViewReservationStatus.RUNNING:
                return next_ == RegionalViewReservationStatus.DONE or next_ == RegionalViewReservationStatus.FAILED
            case RegionalViewReservationStatus.DONE:
                match next_:
                    case RegionalViewReservationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalViewReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional view reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(self.maximum + self.discount, 2)

    def copy(self) -> RegionalViewReservation:
        return RegionalViewReservation(
            code=self.code,
            label=self.label,
            column=self.column,
            sequence=self.sequence,
            budget=self.budget,
            ends_at=self.ends_at,
            category=self.category,
            discount=self.discount,
            created_at=self.created_at,
            maximum=self.maximum,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_view_reservation(code: str, label: str) -> RegionalViewReservation:
    """Starts a regional view reservation in status new."""
    return RegionalViewReservation(
        code=code,
        label=label,
        column="",
        sequence=0,
        budget=0.0,
        ends_at=0,
        category="",
        discount=0.0,
        created_at=0,
        maximum=0.0,
        unit="",
        status=RegionalViewReservationStatus.NEW,
    )


class RegionalViewReservationStore(Protocol):
    """Keeps regional view reservations by code."""

    def find(self, code: str) -> RegionalViewReservation | None: ...

    def save(self, item: RegionalViewReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalViewReservation]: ...


@dataclass
class MemoryRegionalViewReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalViewReservation]
    order: list[str]

    def find(self, code: str) -> RegionalViewReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalViewReservation) -> None:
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

    def list(self) -> list[RegionalViewReservation]:
        out: list[RegionalViewReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_view_reservation_store() -> RegionalViewReservationStore:
    return MemoryRegionalViewReservationStore(items={}, order=[])


@dataclass
class CachedRegionalViewReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalViewReservationStore
    entries: dict[str, RegionalViewReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalViewReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalViewReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalViewReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalViewReservation]:
        return self.inner.list()


def new_cached_regional_view_reservation_store(
    inner: MemoryRegionalViewReservationStore,
    ttl: int,
    clock: Clock,
) -> RegionalViewReservationStore:
    return CachedRegionalViewReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalViewReservationQuery:
    """Selects regional view reservations. Empty fields match all."""

    category: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalViewReservation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalViewReservation]) -> list[RegionalViewReservation]:
        matched: list[RegionalViewReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_view_reservations(
    store: RegionalViewReservationStore,
    query: RegionalViewReservationQuery,
) -> list[RegionalViewReservation]:
    return query.apply(store.list())


class RegionalViewReservationStep(Protocol):
    """One step of the regional view reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalViewReservation, value: float) -> float: ...


@dataclass
class RoundingRegionalViewReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalViewReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRegionalViewReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalViewReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalViewReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalViewReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRegionalViewReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalViewReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalViewReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalViewReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryRegionalViewReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RegionalViewReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalViewReservationEngine:
    """Runs the regional view reservation steps in order and keeps a trace of each."""

    steps: list[RegionalViewReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalViewReservation) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalViewReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_view_reservation_engine(flags: Registry) -> RegionalViewReservationEngine:
    return RegionalViewReservationEngine(
        steps=[RoundingRegionalViewReservationAdjuster(step=0.1), CapRegionalViewReservationAdjuster(cap=9969.0), PercentRegionalViewReservationAdjuster(percent=6.9), FlaggedRegionalViewReservationAdjuster(flags=flags, flag="regional-view-reservation-default", percent=8.9), MinimumRegionalViewReservationAdjuster(minimum=16.7), CategoryRegionalViewReservationAdjuster(factors={"central": 0.85})],
        trace=[],
        floor=1.7,
        ceiling=25920.0,
    )


@dataclass
class RegionalViewReservationView:
    """How screens and exports show a regional view reservation."""

    code_text: str
    label: str
    column: str
    sequence: str
    budget: str
    ends_at: str
    category: str
    discount_text: str
    created_at_text: str
    maximum: str
    unit: str
    status_label: str


def to_regional_view_reservation_view(item: RegionalViewReservation) -> RegionalViewReservationView:
    return RegionalViewReservationView(
        code_text=item.code,
        label=item.label,
        column=item.column,
        sequence=str(item.sequence),
        budget=format(item.budget, ".2f"),
        ends_at=str(item.ends_at),
        category=truncate(item.category, 40),
        discount_text=format(item.discount, ".2f"),
        created_at_text=str(item.created_at),
        maximum=format(item.maximum, ".2f"),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_regional_view_reservation_views(items: list[RegionalViewReservation]) -> list[RegionalViewReservationView]:
    views: list[RegionalViewReservationView] = []
    for item in items:
        views.append(to_regional_view_reservation_view(item))
    return views


def sum_regional_view_reservation_view(view: RegionalViewReservationView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_budget = float(view.budget)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_sequence) + parsed_budget + float(parsed_ends_at)


def regional_view_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_view_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-view-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_view_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def regional_view_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24972.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24972.0:
            break
        spent += amount
        accepted += 1
    return accepted
