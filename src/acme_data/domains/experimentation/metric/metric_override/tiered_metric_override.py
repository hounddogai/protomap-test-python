"""Tiered metric overrides: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class TieredMetricOverrideStatus(StrEnum):
    """Where a tiered metric override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredMetricOverride:
    """A tiered metric override as the metric team keeps it."""

    code: str
    title: str
    freshness_hours: int
    window_days: int
    updated_at: int
    expires_at: int
    grace_days: int
    null_ratio: float
    ratio: float
    status: TieredMetricOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMetricOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredMetricOverrideStatus) -> bool:
        match self.status:
            case TieredMetricOverrideStatus.OPEN:
                match next_:
                    case TieredMetricOverrideStatus.RESOLVED | TieredMetricOverrideStatus.REOPENED:
                        return True
                return False
            case TieredMetricOverrideStatus.IN_REVIEW:
                match next_:
                    case TieredMetricOverrideStatus.RESOLVED:
                        return True
                return False
            case TieredMetricOverrideStatus.RESOLVED:
                return next_ == TieredMetricOverrideStatus.REOPENED or next_ == TieredMetricOverrideStatus.ARCHIVED
            case TieredMetricOverrideStatus.REOPENED:
                match next_:
                    case TieredMetricOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredMetricOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered metric override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.freshness_hours) * self.ratio, 2)

    def copy(self) -> TieredMetricOverride:
        return TieredMetricOverride(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            window_days=self.window_days,
            updated_at=self.updated_at,
            expires_at=self.expires_at,
            grace_days=self.grace_days,
            null_ratio=self.null_ratio,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_metric_override(code: str, title: str) -> TieredMetricOverride:
    """Starts a tiered metric override in status open."""
    return TieredMetricOverride(
        code=code,
        title=title,
        freshness_hours=0,
        window_days=0,
        updated_at=0,
        expires_at=0,
        grace_days=0,
        null_ratio=0.0,
        ratio=0.0,
        status=TieredMetricOverrideStatus.OPEN,
    )


class TieredMetricOverrideStore(Protocol):
    """Keeps tiered metric overrides by code."""

    def find(self, code: str) -> TieredMetricOverride | None: ...

    def save(self, item: TieredMetricOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMetricOverride]: ...


@dataclass
class MemoryTieredMetricOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMetricOverride]
    order: list[str]

    def find(self, code: str) -> TieredMetricOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMetricOverride) -> None:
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

    def list(self) -> list[TieredMetricOverride]:
        out: list[TieredMetricOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_metric_override_store() -> TieredMetricOverrideStore:
    return MemoryTieredMetricOverrideStore(items={}, order=[])


@dataclass
class CachedTieredMetricOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMetricOverrideStore
    entries: dict[str, TieredMetricOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMetricOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMetricOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMetricOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMetricOverride]:
        return self.inner.list()


def new_cached_tiered_metric_override_store(
    inner: MemoryTieredMetricOverrideStore,
    ttl: int,
    clock: Clock,
) -> TieredMetricOverrideStore:
    return CachedTieredMetricOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMetricOverrideQuery:
    """Selects tiered metric overrides. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMetricOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMetricOverride]) -> list[TieredMetricOverride]:
        matched: list[TieredMetricOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_metric_overrides(
    store: TieredMetricOverrideStore,
    query: TieredMetricOverrideQuery,
) -> list[TieredMetricOverride]:
    return query.apply(store.list())


class TieredMetricOverrideStep(Protocol):
    """One step of the tiered metric override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredMetricOverride, value: float) -> float: ...


@dataclass
class PercentTieredMetricOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredMetricOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredMetricOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredMetricOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredMetricOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredMetricOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredMetricOverrideEngine:
    """Runs the tiered metric override steps in order and keeps a trace of each."""

    steps: list[TieredMetricOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredMetricOverride) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredMetricOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_metric_override_engine(flags: Registry) -> TieredMetricOverrideEngine:
    return TieredMetricOverrideEngine(
        steps=[PercentTieredMetricOverrideAdjuster(percent=-16.7), FlaggedTieredMetricOverrideAdjuster(flags=flags, flag="tiered-metric-override-legacy", percent=-5.9), TieredTieredMetricOverrideAdjuster(bounds=[3257.0, 6529.0], rates=[1.15, 1.01])],
        trace=[],
        floor=0.9,
        ceiling=1323.1,
    )


@dataclass
class TieredMetricOverrideView:
    """How screens and exports show a tiered metric override."""

    code: str
    title: str
    freshness_hours_text: str
    window_days: str
    updated_at: str
    expires_at: str
    grace_days: str
    null_ratio: str
    ratio_text: str
    status_label: str


def to_tiered_metric_override_view(item: TieredMetricOverride) -> TieredMetricOverrideView:
    return TieredMetricOverrideView(
        code=item.code,
        title=truncate(item.title, 64),
        freshness_hours_text=str(item.freshness_hours),
        window_days=str(item.window_days),
        updated_at=str(item.updated_at),
        expires_at=str(item.expires_at),
        grace_days=str(item.grace_days),
        null_ratio=format(item.null_ratio, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_metric_override_views(items: list[TieredMetricOverride]) -> list[TieredMetricOverrideView]:
    views: list[TieredMetricOverrideView] = []
    for item in items:
        views.append(to_tiered_metric_override_view(item))
    return views


def sum_tiered_metric_override_view(view: TieredMetricOverrideView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_window_days = int(view.window_days)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_freshness_hours) + float(parsed_window_days) + float(parsed_updated_at)


def tiered_metric_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_tiered_metric_override_code(code: str) -> str:
    """Puts a tiered metric override code in its canonical TMO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TMO-"):
        return clean
    return f"TMO-{clean.replace(' ', '-')}"


def tiered_metric_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
