"""Fallback classification windows: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FallbackClassificationWindowStatus(StrEnum):
    """Where a fallback classification window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackClassificationWindow:
    """The record of a fallback classification window and its current status."""

    code: str
    title: str
    quantity: int
    weight: float
    unit: str
    channel: str
    notes: str
    status: FallbackClassificationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackClassificationWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackClassificationWindowStatus) -> bool:
        match self.status:
            case FallbackClassificationWindowStatus.NEW:
                return next_ == FallbackClassificationWindowStatus.QUEUED
            case FallbackClassificationWindowStatus.QUEUED:
                match next_:
                    case FallbackClassificationWindowStatus.RUNNING | FallbackClassificationWindowStatus.FAILED:
                        return True
                return False
            case FallbackClassificationWindowStatus.RUNNING:
                return next_ == FallbackClassificationWindowStatus.DONE or next_ == FallbackClassificationWindowStatus.FAILED
            case FallbackClassificationWindowStatus.DONE:
                return next_ == FallbackClassificationWindowStatus.FAILED
        return False

    def move_to(self, next_: FallbackClassificationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback classification window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(float(self.quantity) * self.weight, 2)

    def copy(self) -> FallbackClassificationWindow:
        return FallbackClassificationWindow(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            weight=self.weight,
            unit=self.unit,
            channel=self.channel,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_classification_window(code: str, title: str) -> FallbackClassificationWindow:
    """Starts a fallback classification window in status new."""
    return FallbackClassificationWindow(
        code=code,
        title=title,
        quantity=0,
        weight=0.0,
        unit="",
        channel="",
        notes="",
        status=FallbackClassificationWindowStatus.NEW,
    )


class FallbackClassificationWindowStore(Protocol):
    """Keeps fallback classification windows by code."""

    def find(self, code: str) -> FallbackClassificationWindow | None: ...

    def save(self, item: FallbackClassificationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackClassificationWindow]: ...


@dataclass
class MemoryFallbackClassificationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackClassificationWindow]
    order: list[str]

    def find(self, code: str) -> FallbackClassificationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackClassificationWindow) -> None:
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

    def list(self) -> list[FallbackClassificationWindow]:
        out: list[FallbackClassificationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_classification_window_store() -> FallbackClassificationWindowStore:
    return MemoryFallbackClassificationWindowStore(items={}, order=[])


@dataclass
class CachedFallbackClassificationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackClassificationWindowStore
    entries: dict[str, FallbackClassificationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackClassificationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackClassificationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackClassificationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackClassificationWindow]:
        return self.inner.list()


def new_cached_fallback_classification_window_store(
    inner: MemoryFallbackClassificationWindowStore,
    ttl: int,
    clock: Clock,
) -> FallbackClassificationWindowStore:
    return CachedFallbackClassificationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackClassificationWindowQuery:
    """Selects fallback classification windows. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackClassificationWindow) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackClassificationWindow]) -> list[FallbackClassificationWindow]:
        matched: list[FallbackClassificationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_classification_windows(
    store: FallbackClassificationWindowStore,
    query: FallbackClassificationWindowQuery,
) -> list[FallbackClassificationWindow]:
    return query.apply(store.list())


class FallbackClassificationWindowStep(Protocol):
    """One step of the fallback classification window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackClassificationWindow, value: float) -> float: ...


@dataclass
class CapFallbackClassificationWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackClassificationWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackClassificationWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackClassificationWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentFallbackClassificationWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackClassificationWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackClassificationWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackClassificationWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackClassificationWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackClassificationWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackClassificationWindowEngine:
    """Runs the fallback classification window steps in order and keeps a trace of each."""

    steps: list[FallbackClassificationWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackClassificationWindow) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackClassificationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_classification_window_engine() -> FallbackClassificationWindowEngine:
    return FallbackClassificationWindowEngine(
        steps=[CapFallbackClassificationWindowAdjuster(cap=2013.0), RoundingFallbackClassificationWindowAdjuster(step=0.05), PercentFallbackClassificationWindowAdjuster(percent=-11.3), MinimumFallbackClassificationWindowAdjuster(minimum=14.4), TieredFallbackClassificationWindowAdjuster(bounds=[1261.0, 4184.0, 4222.0, 9478.0], rates=[0.91, 1.13, 0.86, 1.18])],
        trace=[],
        floor=1.7,
        ceiling=81930.0,
    )


@dataclass
class FallbackClassificationWindowView:
    """How screens and exports show a fallback classification window."""

    code: str
    title: str
    quantity: str
    weight: str
    unit: str
    channel: str
    notes: str
    status_label: str


def to_fallback_classification_window_view(item: FallbackClassificationWindow) -> FallbackClassificationWindowView:
    return FallbackClassificationWindowView(
        code=truncate(item.code, 40),
        title=item.title,
        quantity=str(item.quantity),
        weight=format(item.weight, ".2f"),
        unit=truncate(item.unit, 64),
        channel=truncate(item.channel, 64),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_classification_window_views(
    items: list[FallbackClassificationWindow],
) -> list[FallbackClassificationWindowView]:
    views: list[FallbackClassificationWindowView] = []
    for item in items:
        views.append(to_fallback_classification_window_view(item))
    return views


def sum_fallback_classification_window_view(view: FallbackClassificationWindowView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_weight = float(view.weight)
    return float(parsed_quantity) + parsed_weight


def fallback_classification_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def fallback_classification_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_classification_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
