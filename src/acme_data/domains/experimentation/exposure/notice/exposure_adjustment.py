"""Exposure adjustments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ExposureAdjustmentStatus(StrEnum):
    """Where a exposure adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExposureAdjustment:
    """A exposure adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    locale: str
    unit: str
    watermark: int
    status: ExposureAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExposureAdjustmentStatus) -> bool:
        match self.status:
            case ExposureAdjustmentStatus.PROPOSED:
                match next_:
                    case ExposureAdjustmentStatus.APPROVED | ExposureAdjustmentStatus.REJECTED:
                        return True
                return False
            case ExposureAdjustmentStatus.APPROVED:
                return next_ == ExposureAdjustmentStatus.REJECTED or next_ == ExposureAdjustmentStatus.WITHDRAWN
            case ExposureAdjustmentStatus.REJECTED:
                match next_:
                    case ExposureAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> ExposureAdjustment:
        return ExposureAdjustment(
            code=self.code,
            name=self.name,
            active=self.active,
            locale=self.locale,
            unit=self.unit,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_exposure_adjustment(code: str, name: str) -> ExposureAdjustment:
    """Starts a exposure adjustment in status proposed."""
    return ExposureAdjustment(
        code=code,
        name=name,
        active=False,
        locale="",
        unit="",
        watermark=0,
        status=ExposureAdjustmentStatus.PROPOSED,
    )


class ExposureAdjustmentStore(Protocol):
    """Keeps exposure adjustments by code."""

    def find(self, code: str) -> ExposureAdjustment | None: ...

    def save(self, item: ExposureAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureAdjustment]: ...


@dataclass
class MemoryExposureAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureAdjustment]
    order: list[str]

    def find(self, code: str) -> ExposureAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureAdjustment) -> None:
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

    def list(self) -> list[ExposureAdjustment]:
        out: list[ExposureAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_adjustment_store() -> ExposureAdjustmentStore:
    return MemoryExposureAdjustmentStore(items={}, order=[])


@dataclass
class CachedExposureAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureAdjustmentStore
    entries: dict[str, ExposureAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureAdjustment]:
        return self.inner.list()


def new_cached_exposure_adjustment_store(
    inner: MemoryExposureAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ExposureAdjustmentStore:
    return CachedExposureAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExposureAdjustmentQuery:
    """Selects exposure adjustments. Empty fields match all."""

    locale: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureAdjustment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureAdjustment]) -> list[ExposureAdjustment]:
        matched: list[ExposureAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_adjustments(
    store: ExposureAdjustmentStore,
    query: ExposureAdjustmentQuery,
) -> list[ExposureAdjustment]:
    return query.apply(store.list())


class ExposureAdjustmentFactor(Protocol):
    """One step of the exposure adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureAdjustment, value: float) -> float: ...


@dataclass
class MinimumExposureAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredExposureAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingExposureAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentExposureAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExposureAdjustmentEngine:
    """Runs the exposure adjustment steps in order and keeps a trace of each."""

    steps: list[ExposureAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExposureAdjustment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_exposure_adjustment_engine() -> ExposureAdjustmentEngine:
    return ExposureAdjustmentEngine(
        steps=[MinimumExposureAdjustmentAdjuster(minimum=5.8), TieredExposureAdjustmentAdjuster(bounds=[953.0, 1327.0, 3336.0, 7853.0], rates=[1.12, 1.1, 1.16, 1.04]), RoundingExposureAdjustmentAdjuster(step=0.5), PercentExposureAdjustmentAdjuster(percent=-12.5)],
        trace=[],
        floor=3.3,
        ceiling=85134.5,
    )


@dataclass
class ExposureAdjustmentView:
    """How screens and exports show a exposure adjustment."""

    code_text: str
    name: str
    active: str
    locale_text: str
    unit_text: str
    watermark: str
    status_label: str


def to_exposure_adjustment_view(item: ExposureAdjustment) -> ExposureAdjustmentView:
    return ExposureAdjustmentView(
        code_text=item.code,
        name=item.name,
        active=f"{item.active}",
        locale_text=truncate(item.locale, 64),
        unit_text=item.unit,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_adjustment_views(items: list[ExposureAdjustment]) -> list[ExposureAdjustmentView]:
    views: list[ExposureAdjustmentView] = []
    for item in items:
        views.append(to_exposure_adjustment_view(item))
    return views


def sum_exposure_adjustment_view(view: ExposureAdjustmentView) -> float:
    parsed_watermark = int(view.watermark)
    return float(parsed_watermark)


def classify_exposure_adjustment(score: float) -> str:
    """Names the band a exposure adjustment score falls in."""
    if score < 48.3:
        return "medium"
    if score < 61.6:
        return "ok"
    return "critical"


def exposure_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62107.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62107.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_exposure_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
