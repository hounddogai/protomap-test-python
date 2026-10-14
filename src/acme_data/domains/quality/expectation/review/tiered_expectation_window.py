"""Tiered expectation windows: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class TieredExpectationWindowStatus(StrEnum):
    """Where a tiered expectation window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredExpectationWindow:
    """A tiered expectation window. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    weight: float
    updated_at: int
    batch_size: int
    rate: float
    floor_value: float
    category: str
    status: TieredExpectationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExpectationWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredExpectationWindowStatus) -> bool:
        match self.status:
            case TieredExpectationWindowStatus.PLANNED:
                return next_ == TieredExpectationWindowStatus.COMPLETED or next_ == TieredExpectationWindowStatus.CANCELLED
            case TieredExpectationWindowStatus.SCHEDULED:
                match next_:
                    case TieredExpectationWindowStatus.IN_PROGRESS:
                        return True
                return False
            case TieredExpectationWindowStatus.IN_PROGRESS:
                match next_:
                    case TieredExpectationWindowStatus.COMPLETED:
                        return True
                return False
            case TieredExpectationWindowStatus.COMPLETED:
                match next_:
                    case TieredExpectationWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredExpectationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered expectation window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(self.weight - self.floor_value, 2)

    def copy(self) -> TieredExpectationWindow:
        return TieredExpectationWindow(
            code=self.code,
            label=self.label,
            budget=self.budget,
            weight=self.weight,
            updated_at=self.updated_at,
            batch_size=self.batch_size,
            rate=self.rate,
            floor_value=self.floor_value,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_expectation_window(code: str, label: str) -> TieredExpectationWindow:
    """Starts a tiered expectation window in status planned."""
    return TieredExpectationWindow(
        code=code,
        label=label,
        budget=0.0,
        weight=0.0,
        updated_at=0,
        batch_size=0,
        rate=0.0,
        floor_value=0.0,
        category="",
        status=TieredExpectationWindowStatus.PLANNED,
    )


class TieredExpectationWindowStore(Protocol):
    """Keeps tiered expectation windows by code."""

    def find(self, code: str) -> TieredExpectationWindow | None: ...

    def save(self, item: TieredExpectationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredExpectationWindow]: ...


@dataclass
class MemoryTieredExpectationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredExpectationWindow]
    order: list[str]

    def find(self, code: str) -> TieredExpectationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredExpectationWindow) -> None:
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

    def list(self) -> list[TieredExpectationWindow]:
        out: list[TieredExpectationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_expectation_window_store() -> TieredExpectationWindowStore:
    return MemoryTieredExpectationWindowStore(items={}, order=[])


@dataclass
class CachedTieredExpectationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredExpectationWindowStore
    entries: dict[str, TieredExpectationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredExpectationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredExpectationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredExpectationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredExpectationWindow]:
        return self.inner.list()


def new_cached_tiered_expectation_window_store(
    inner: MemoryTieredExpectationWindowStore,
    ttl: int,
    clock: Clock,
) -> TieredExpectationWindowStore:
    return CachedTieredExpectationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredExpectationWindowQuery:
    """Selects tiered expectation windows. Empty fields match all."""

    category: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredExpectationWindow) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredExpectationWindow]) -> list[TieredExpectationWindow]:
        matched: list[TieredExpectationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_expectation_windows(
    store: TieredExpectationWindowStore,
    query: TieredExpectationWindowQuery,
) -> list[TieredExpectationWindow]:
    return query.apply(store.list())


class TieredExpectationWindowStep(Protocol):
    """One step of the tiered expectation window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExpectationWindow, value: float) -> float: ...


@dataclass
class CategoryTieredExpectationWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: TieredExpectationWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredExpectationWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredExpectationWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredExpectationWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredExpectationWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExpectationWindowEngine:
    """Runs the tiered expectation window steps in order and keeps a trace of each."""

    steps: list[TieredExpectationWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredExpectationWindow) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredExpectationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_expectation_window_engine(flags: Registry) -> TieredExpectationWindowEngine:
    return TieredExpectationWindowEngine(
        steps=[CategoryTieredExpectationWindowAdjuster(factors={"west": 1.21}), PercentTieredExpectationWindowAdjuster(percent=15.7), FlaggedTieredExpectationWindowAdjuster(flags=flags, flag="tiered-expectation-window-manual", percent=0.8)],
        trace=[],
        floor=4.5,
        ceiling=64490.4,
    )


def tiered_expectation_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6090.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6090.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_expectation_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
