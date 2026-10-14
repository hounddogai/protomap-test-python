"""Legacy expectation reservations: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacyExpectationReservationStatus(StrEnum):
    """Where a legacy expectation reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyExpectationReservation:
    """A legacy expectation reservation as the expectation team keeps it."""

    code: str
    title: str
    version: int
    drift: float
    channel: str
    threshold: float
    unit: str
    revision: int
    bytes_scanned: int
    attempts: int
    status: LegacyExpectationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExpectationReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyExpectationReservationStatus) -> bool:
        match self.status:
            case LegacyExpectationReservationStatus.NEW:
                return next_ == LegacyExpectationReservationStatus.QUEUED
            case LegacyExpectationReservationStatus.QUEUED:
                match next_:
                    case LegacyExpectationReservationStatus.DONE | LegacyExpectationReservationStatus.FAILED:
                        return True
                return False
            case LegacyExpectationReservationStatus.RUNNING:
                match next_:
                    case LegacyExpectationReservationStatus.DONE:
                        return True
                return False
            case LegacyExpectationReservationStatus.DONE:
                return next_ == LegacyExpectationReservationStatus.FAILED
        return False

    def move_to(self, next_: LegacyExpectationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy expectation reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(float(self.attempts) + float(self.revision), 2)

    def copy(self) -> LegacyExpectationReservation:
        return LegacyExpectationReservation(
            code=self.code,
            title=self.title,
            version=self.version,
            drift=self.drift,
            channel=self.channel,
            threshold=self.threshold,
            unit=self.unit,
            revision=self.revision,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_expectation_reservation(code: str, title: str) -> LegacyExpectationReservation:
    """Starts a legacy expectation reservation in status new."""
    return LegacyExpectationReservation(
        code=code,
        title=title,
        version=0,
        drift=0.0,
        channel="",
        threshold=0.0,
        unit="",
        revision=0,
        bytes_scanned=0,
        attempts=0,
        status=LegacyExpectationReservationStatus.NEW,
    )


class LegacyExpectationReservationStore(Protocol):
    """Keeps legacy expectation reservations by code."""

    def find(self, code: str) -> LegacyExpectationReservation | None: ...

    def save(self, item: LegacyExpectationReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyExpectationReservation]: ...


@dataclass
class MemoryLegacyExpectationReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyExpectationReservation]
    order: list[str]

    def find(self, code: str) -> LegacyExpectationReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyExpectationReservation) -> None:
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

    def list(self) -> list[LegacyExpectationReservation]:
        out: list[LegacyExpectationReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_expectation_reservation_store() -> LegacyExpectationReservationStore:
    return MemoryLegacyExpectationReservationStore(items={}, order=[])


@dataclass
class CachedLegacyExpectationReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyExpectationReservationStore
    entries: dict[str, LegacyExpectationReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyExpectationReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyExpectationReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyExpectationReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyExpectationReservation]:
        return self.inner.list()


def new_cached_legacy_expectation_reservation_store(
    inner: MemoryLegacyExpectationReservationStore,
    ttl: int,
    clock: Clock,
) -> LegacyExpectationReservationStore:
    return CachedLegacyExpectationReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyExpectationReservationQuery:
    """Selects legacy expectation reservations. Empty fields match all."""

    channel: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyExpectationReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyExpectationReservation]) -> list[LegacyExpectationReservation]:
        matched: list[LegacyExpectationReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_expectation_reservations(
    store: LegacyExpectationReservationStore,
    query: LegacyExpectationReservationQuery,
) -> list[LegacyExpectationReservation]:
    return query.apply(store.list())


class LegacyExpectationReservationAdjuster(Protocol):
    """One step of the legacy expectation reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExpectationReservation, value: float) -> float: ...


@dataclass
class LegacyExpectationReservationDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: LegacyExpectationReservation, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class TieredLegacyExpectationReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyExpectationReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelLegacyExpectationReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LegacyExpectationReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyExpectationReservationEngine:
    """Runs the legacy expectation reservation steps in order and keeps a trace of each."""

    steps: list[LegacyExpectationReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyExpectationReservation) -> float:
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

    def evaluate_all(self, items: list[LegacyExpectationReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_expectation_reservation_engine() -> LegacyExpectationReservationEngine:
    return LegacyExpectationReservationEngine(
        steps=[LegacyExpectationReservationDriftOffsetAdjuster(weight=0.84), TieredLegacyExpectationReservationAdjuster(bounds=[461.0, 3844.0], rates=[1.04, 0.87]), ChannelLegacyExpectationReservationAdjuster(factors={"north": 1.39})],
        trace=[],
        floor=4.2,
        ceiling=40568.6,
    )


@dataclass
class LegacyExpectationReservationView:
    """How screens and exports show a legacy expectation reservation."""

    code: str
    title: str
    version_text: str
    drift: str
    channel: str
    threshold_text: str
    unit: str
    revision_text: str
    bytes_scanned: str
    attempts: str
    status_label: str


def to_legacy_expectation_reservation_view(item: LegacyExpectationReservation) -> LegacyExpectationReservationView:
    return LegacyExpectationReservationView(
        code=item.code,
        title=item.title,
        version_text=str(item.version),
        drift=format(item.drift, ".2f"),
        channel=item.channel,
        threshold_text=format(item.threshold, ".2f"),
        unit=item.unit,
        revision_text=str(item.revision),
        bytes_scanned=str(item.bytes_scanned),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_expectation_reservation_views(
    items: list[LegacyExpectationReservation],
) -> list[LegacyExpectationReservationView]:
    views: list[LegacyExpectationReservationView] = []
    for item in items:
        views.append(to_legacy_expectation_reservation_view(item))
    return views


def sum_legacy_expectation_reservation_view(view: LegacyExpectationReservationView) -> float:
    parsed_version = int(view.version_text)
    parsed_drift = float(view.drift)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_version) + parsed_drift + parsed_threshold


def legacy_expectation_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76023.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76023.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_expectation_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_expectation_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def legacy_expectation_reservation_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
