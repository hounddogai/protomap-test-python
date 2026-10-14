"""Purpose schedules: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PurposeScheduleStatus(StrEnum):
    """Where a purpose schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeSchedule:
    """A purpose schedule. Its code is unique within a tenant."""

    code: str
    title: str
    batch_size: int
    retries: int
    bytes_scanned: int
    currency: str
    amount: float
    unit: str
    status: PurposeScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeScheduleStatus) -> bool:
        match self.status:
            case PurposeScheduleStatus.OPEN:
                match next_:
                    case PurposeScheduleStatus.REOPENED:
                        return True
                return False
            case PurposeScheduleStatus.IN_REVIEW:
                match next_:
                    case PurposeScheduleStatus.REOPENED | PurposeScheduleStatus.ARCHIVED:
                        return True
                return False
            case PurposeScheduleStatus.RESOLVED:
                match next_:
                    case PurposeScheduleStatus.REOPENED:
                        return True
                return False
            case PurposeScheduleStatus.REOPENED:
                return next_ == PurposeScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: PurposeScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(float(self.batch_size) - self.amount, 2)

    def copy(self) -> PurposeSchedule:
        return PurposeSchedule(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            retries=self.retries,
            bytes_scanned=self.bytes_scanned,
            currency=self.currency,
            amount=self.amount,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_purpose_schedule(code: str, title: str) -> PurposeSchedule:
    """Starts a purpose schedule in status open."""
    return PurposeSchedule(
        code=code,
        title=title,
        batch_size=0,
        retries=0,
        bytes_scanned=0,
        currency="",
        amount=0.0,
        unit="",
        status=PurposeScheduleStatus.OPEN,
    )


class PurposeScheduleStore(Protocol):
    """Keeps purpose schedules by code."""

    def find(self, code: str) -> PurposeSchedule | None: ...

    def save(self, item: PurposeSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeSchedule]: ...


@dataclass
class MemoryPurposeScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeSchedule]
    order: list[str]

    def find(self, code: str) -> PurposeSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeSchedule) -> None:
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

    def list(self) -> list[PurposeSchedule]:
        out: list[PurposeSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_schedule_store() -> PurposeScheduleStore:
    return MemoryPurposeScheduleStore(items={}, order=[])


@dataclass
class CachedPurposeScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeScheduleStore
    entries: dict[str, PurposeSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeSchedule]:
        return self.inner.list()


def new_cached_purpose_schedule_store(
    inner: MemoryPurposeScheduleStore,
    ttl: int,
    clock: Clock,
) -> PurposeScheduleStore:
    return CachedPurposeScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeScheduleQuery:
    """Selects purpose schedules. Empty fields match all."""

    unit: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeSchedule) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeSchedule]) -> list[PurposeSchedule]:
        matched: list[PurposeSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_schedules(store: PurposeScheduleStore, query: PurposeScheduleQuery) -> list[PurposeSchedule]:
    return query.apply(store.list())


class PurposeScheduleFactor(Protocol):
    """One step of the purpose schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeSchedule, value: float) -> float: ...


@dataclass
class TieredPurposeScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPurposeScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPurposeScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitPurposeScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PurposeSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PurposeScheduleEngine:
    """Runs the purpose schedule steps in order and keeps a trace of each."""

    steps: list[PurposeScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PurposeSchedule) -> float:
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

    def evaluate_all(self, items: list[PurposeSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_purpose_schedule_engine() -> PurposeScheduleEngine:
    return PurposeScheduleEngine(
        steps=[TieredPurposeScheduleAdjuster(bounds=[2578.0, 9674.0], rates=[1.17, 0.92]), MinimumPurposeScheduleAdjuster(minimum=17.7), RoundingPurposeScheduleAdjuster(step=0.05), UnitPurposeScheduleAdjuster(factors={"east": 1.25})],
        trace=[],
        floor=3.4,
        ceiling=47366.4,
    )


@dataclass
class PurposeScheduleView:
    """How screens and exports show a purpose schedule."""

    code: str
    title: str
    batch_size_text: str
    retries: str
    bytes_scanned_text: str
    currency: str
    amount_text: str
    unit: str
    status_label: str


def to_purpose_schedule_view(item: PurposeSchedule) -> PurposeScheduleView:
    return PurposeScheduleView(
        code=truncate(item.code, 64),
        title=item.title,
        batch_size_text=str(item.batch_size),
        retries=str(item.retries),
        bytes_scanned_text=str(item.bytes_scanned),
        currency=item.currency,
        amount_text=format(item.amount, ".2f"),
        unit=truncate(item.unit, 80),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_schedule_views(items: list[PurposeSchedule]) -> list[PurposeScheduleView]:
    views: list[PurposeScheduleView] = []
    for item in items:
        views.append(to_purpose_schedule_view(item))
    return views


def sum_purpose_schedule_view(view: PurposeScheduleView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_retries = int(view.retries)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_batch_size) + float(parsed_retries) + float(parsed_bytes_scanned)


def purpose_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def purpose_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
