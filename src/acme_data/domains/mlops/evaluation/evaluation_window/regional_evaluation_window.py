"""Regional evaluation windows: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.variance.lenient_feature_view_reservation import (
    LenientFeatureViewReservation,
)
from acme_data.domains.mlops.feature_view.variance.tiered_feature_view_record import (
    tiered_feature_view_record_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalEvaluationWindowStatus(StrEnum):
    """Where a regional evaluation window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalEvaluationWindow:
    """One regional evaluation window, with what the planners need to act on it."""

    code: str
    label: str
    accuracy: float
    phone: str
    locale: str
    country: str
    ratio: float
    batch_size: int
    title: str
    status: RegionalEvaluationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalEvaluationWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalEvaluationWindowStatus) -> bool:
        match self.status:
            case RegionalEvaluationWindowStatus.OPEN:
                return next_ == RegionalEvaluationWindowStatus.IN_REVIEW
            case RegionalEvaluationWindowStatus.IN_REVIEW:
                match next_:
                    case RegionalEvaluationWindowStatus.ARCHIVED:
                        return True
                return False
            case RegionalEvaluationWindowStatus.RESOLVED:
                match next_:
                    case RegionalEvaluationWindowStatus.ARCHIVED:
                        return True
                return False
            case RegionalEvaluationWindowStatus.REOPENED:
                match next_:
                    case RegionalEvaluationWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalEvaluationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional evaluation window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional evaluation window'} {self.code}"

    def effective_load(self) -> float:
        return round(self.ratio - float(self.batch_size), 2)

    def copy(self) -> RegionalEvaluationWindow:
        return RegionalEvaluationWindow(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            phone=self.phone,
            locale=self.locale,
            country=self.country,
            ratio=self.ratio,
            batch_size=self.batch_size,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_evaluation_window(code: str, label: str) -> RegionalEvaluationWindow:
    """Starts a regional evaluation window in status open."""
    return RegionalEvaluationWindow(
        code=code,
        label=label,
        accuracy=0.0,
        phone="",
        locale="",
        country="",
        ratio=0.0,
        batch_size=0,
        title="",
        status=RegionalEvaluationWindowStatus.OPEN,
    )


class RegionalEvaluationWindowStore(Protocol):
    """Keeps regional evaluation windows by code."""

    def find(self, code: str) -> RegionalEvaluationWindow | None: ...

    def save(self, item: RegionalEvaluationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalEvaluationWindow]: ...


@dataclass
class MemoryRegionalEvaluationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalEvaluationWindow]
    order: list[str]

    def find(self, code: str) -> RegionalEvaluationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalEvaluationWindow) -> None:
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

    def list(self) -> list[RegionalEvaluationWindow]:
        out: list[RegionalEvaluationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_evaluation_window_store() -> RegionalEvaluationWindowStore:
    return MemoryRegionalEvaluationWindowStore(items={}, order=[])


@dataclass
class CachedRegionalEvaluationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalEvaluationWindowStore
    entries: dict[str, RegionalEvaluationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalEvaluationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalEvaluationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalEvaluationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalEvaluationWindow]:
        return self.inner.list()


def new_cached_regional_evaluation_window_store(
    inner: MemoryRegionalEvaluationWindowStore,
    ttl: int,
    clock: Clock,
) -> RegionalEvaluationWindowStore:
    return CachedRegionalEvaluationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalEvaluationWindowQuery:
    """Selects regional evaluation windows. Empty fields match all."""

    locale: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalEvaluationWindow) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalEvaluationWindow]) -> list[RegionalEvaluationWindow]:
        matched: list[RegionalEvaluationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_evaluation_windows(
    store: RegionalEvaluationWindowStore,
    query: RegionalEvaluationWindowQuery,
) -> list[RegionalEvaluationWindow]:
    return query.apply(store.list())


class RegionalEvaluationWindowStep(Protocol):
    """One step of the regional evaluation window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalEvaluationWindow, value: float) -> float: ...


@dataclass
class LocaleRegionalEvaluationWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalEvaluationWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRegionalEvaluationWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalEvaluationWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalEvaluationWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalEvaluationWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalEvaluationWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalEvaluationWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalEvaluationWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalEvaluationWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalEvaluationWindowEngine:
    """Runs the regional evaluation window steps in order and keeps a trace of each."""

    steps: list[RegionalEvaluationWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalEvaluationWindow) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[RegionalEvaluationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_evaluation_window_engine() -> RegionalEvaluationWindowEngine:
    return RegionalEvaluationWindowEngine(
        steps=[LocaleRegionalEvaluationWindowAdjuster(factors={"central": 1.22, "south": 0.95}), PercentRegionalEvaluationWindowAdjuster(percent=5.5), CapRegionalEvaluationWindowAdjuster(cap=14326.0), TieredRegionalEvaluationWindowAdjuster(bounds=[1640.0, 5055.0, 6678.0], rates=[1.13, 0.95, 0.9]), RoundingRegionalEvaluationWindowAdjuster(step=0.5)],
        trace=[],
        floor=2.3,
        ceiling=89370.8,
    )


@dataclass
class RegionalEvaluationWindowView:
    """How screens and exports show a regional evaluation window."""

    code: str
    label_text: str
    accuracy: str
    phone: str
    locale: str
    country: str
    ratio: str
    batch_size: str
    title: str
    status_label: str


def to_regional_evaluation_window_view(item: RegionalEvaluationWindow) -> RegionalEvaluationWindowView:
    return RegionalEvaluationWindowView(
        code=item.code,
        label_text=item.label,
        accuracy=format(item.accuracy, ".2f"),
        phone=item.phone,
        locale=truncate(item.locale, 80),
        country=item.country,
        ratio=format(item.ratio, ".2f"),
        batch_size=str(item.batch_size),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_regional_evaluation_window_views(
    items: list[RegionalEvaluationWindow],
) -> list[RegionalEvaluationWindowView]:
    views: list[RegionalEvaluationWindowView] = []
    for item in items:
        views.append(to_regional_evaluation_window_view(item))
    return views


def sum_regional_evaluation_window_view(view: RegionalEvaluationWindowView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_ratio = float(view.ratio)
    parsed_batch_size = int(view.batch_size)
    return parsed_accuracy + parsed_ratio + float(parsed_batch_size)


def classify_regional_evaluation_window(score: float) -> str:
    """Names the band a regional evaluation window score falls in."""
    if score < 51.8:
        return "low"
    if score < 76.0:
        return "critical"
    return "watch"


def regional_evaluation_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_lenient_feature_view_reservations_for_window(
    items: list[LenientFeatureViewReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_regional_evaluation_windows_from_reservation(
    items: list[LenientFeatureViewReservation],
) -> list[RegionalEvaluationWindow]:
    out: list[RegionalEvaluationWindow] = []
    for item in items:
        derived = new_regional_evaluation_window(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_regional_evaluation_window(item: RegionalEvaluationWindow) -> str:
    return tiered_feature_view_record_bucket(item.effective_load())
