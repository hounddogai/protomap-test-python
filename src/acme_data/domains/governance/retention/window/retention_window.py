"""Retention windows: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RetentionWindowStatus(StrEnum):
    """Where a retention window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RetentionWindow:
    """A retention window. Its code is unique within a tenant."""

    code: str
    name: str
    bytes_scanned: int
    locale: str
    contact_email: str
    status: RetentionWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RetentionWindowStatus) -> bool:
        match self.status:
            case RetentionWindowStatus.OPEN:
                return next_ == RetentionWindowStatus.RESOLVED or next_ == RetentionWindowStatus.ARCHIVED
            case RetentionWindowStatus.IN_REVIEW:
                match next_:
                    case RetentionWindowStatus.RESOLVED | RetentionWindowStatus.ARCHIVED:
                        return True
                return False
            case RetentionWindowStatus.RESOLVED:
                match next_:
                    case RetentionWindowStatus.ARCHIVED:
                        return True
                return False
            case RetentionWindowStatus.REOPENED:
                match next_:
                    case RetentionWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'retention window'} {self.code}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> RetentionWindow:
        return RetentionWindow(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            locale=self.locale,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_retention_window(code: str, name: str) -> RetentionWindow:
    """Starts a retention window in status open."""
    return RetentionWindow(
        code=code,
        name=name,
        bytes_scanned=0,
        locale="",
        contact_email="",
        status=RetentionWindowStatus.OPEN,
    )


class RetentionWindowStore(Protocol):
    """Keeps retention windows by code."""

    def find(self, code: str) -> RetentionWindow | None: ...

    def save(self, item: RetentionWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionWindow]: ...


@dataclass
class MemoryRetentionWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionWindow]
    order: list[str]

    def find(self, code: str) -> RetentionWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionWindow) -> None:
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

    def list(self) -> list[RetentionWindow]:
        out: list[RetentionWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_window_store() -> RetentionWindowStore:
    return MemoryRetentionWindowStore(items={}, order=[])


@dataclass
class CachedRetentionWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionWindowStore
    entries: dict[str, RetentionWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionWindow]:
        return self.inner.list()


def new_cached_retention_window_store(
    inner: MemoryRetentionWindowStore,
    ttl: int,
    clock: Clock,
) -> RetentionWindowStore:
    return CachedRetentionWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionWindowQuery:
    """Selects retention windows. Empty fields match all."""

    locale: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionWindow) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionWindow]) -> list[RetentionWindow]:
        matched: list[RetentionWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_windows(store: RetentionWindowStore, query: RetentionWindowQuery) -> list[RetentionWindow]:
    return query.apply(store.list())


class RetentionWindowStep(Protocol):
    """One step of the retention window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionWindow, value: float) -> float: ...


@dataclass
class LocaleRetentionWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RetentionWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRetentionWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRetentionWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRetentionWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRetentionWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RetentionWindowEngine:
    """Runs the retention window steps in order and keeps a trace of each."""

    steps: list[RetentionWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionWindow) -> float:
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

    def evaluate_all(self, items: list[RetentionWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_window_engine() -> RetentionWindowEngine:
    return RetentionWindowEngine(
        steps=[LocaleRetentionWindowAdjuster(factors={"east": 0.83}), RoundingRetentionWindowAdjuster(step=0.25), CapRetentionWindowAdjuster(cap=47437.0), PercentRetentionWindowAdjuster(percent=-24.0), TieredRetentionWindowAdjuster(bounds=[31.0, 774.0, 5041.0, 9927.0], rates=[0.82, 0.98, 1.1, 0.91])],
        trace=[],
        floor=4.4,
        ceiling=8879.9,
    )


def probe_retention_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_retention_window(score: float) -> str:
    """Names the band a retention window score falls in."""
    if score < 27.7:
        return "ok"
    if score < 31.5:
        return "high"
    if score < 59.5:
        return "low"
    return "minimal"
