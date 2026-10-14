"""Regional backfill bundles: the record, its stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalBackfillBundleStatus(StrEnum):
    """Where a regional backfill bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalBackfillBundle:
    """A regional backfill bundle as the backfill team keeps it."""

    code: str
    title: str
    accuracy: float
    expires_at: int
    segment: str
    status: RegionalBackfillBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBackfillBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalBackfillBundleStatus) -> bool:
        match self.status:
            case RegionalBackfillBundleStatus.OPEN:
                return next_ == RegionalBackfillBundleStatus.IN_REVIEW
            case RegionalBackfillBundleStatus.IN_REVIEW:
                match next_:
                    case RegionalBackfillBundleStatus.RESOLVED | RegionalBackfillBundleStatus.REOPENED:
                        return True
                return False
            case RegionalBackfillBundleStatus.RESOLVED:
                return next_ == RegionalBackfillBundleStatus.REOPENED
            case RegionalBackfillBundleStatus.REOPENED:
                match next_:
                    case RegionalBackfillBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalBackfillBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional backfill bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.expires_at) * self.accuracy, 2)

    def copy(self) -> RegionalBackfillBundle:
        return RegionalBackfillBundle(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            expires_at=self.expires_at,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_backfill_bundle(code: str, title: str) -> RegionalBackfillBundle:
    """Starts a regional backfill bundle in status open."""
    return RegionalBackfillBundle(
        code=code,
        title=title,
        accuracy=0.0,
        expires_at=0,
        segment="",
        status=RegionalBackfillBundleStatus.OPEN,
    )


class RegionalBackfillBundleStore(Protocol):
    """Keeps regional backfill bundles by code."""

    def find(self, code: str) -> RegionalBackfillBundle | None: ...

    def save(self, item: RegionalBackfillBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBackfillBundle]: ...


@dataclass
class MemoryRegionalBackfillBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBackfillBundle]
    order: list[str]

    def find(self, code: str) -> RegionalBackfillBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBackfillBundle) -> None:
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

    def list(self) -> list[RegionalBackfillBundle]:
        out: list[RegionalBackfillBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_backfill_bundle_store() -> RegionalBackfillBundleStore:
    return MemoryRegionalBackfillBundleStore(items={}, order=[])


@dataclass
class CachedRegionalBackfillBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBackfillBundleStore
    entries: dict[str, RegionalBackfillBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBackfillBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBackfillBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBackfillBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBackfillBundle]:
        return self.inner.list()


def new_cached_regional_backfill_bundle_store(
    inner: MemoryRegionalBackfillBundleStore,
    ttl: int,
    clock: Clock,
) -> RegionalBackfillBundleStore:
    return CachedRegionalBackfillBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBackfillBundleQuery:
    """Selects regional backfill bundles. Empty fields match all."""

    segment: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBackfillBundle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBackfillBundle]) -> list[RegionalBackfillBundle]:
        matched: list[RegionalBackfillBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_backfill_bundles(
    store: RegionalBackfillBundleStore,
    query: RegionalBackfillBundleQuery,
) -> list[RegionalBackfillBundle]:
    return query.apply(store.list())


class RegionalBackfillBundleModifier(Protocol):
    """One step of the regional backfill bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalBackfillBundle, value: float) -> float: ...


@dataclass
class CapRegionalBackfillBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalBackfillBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentRegionalBackfillBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RegionalBackfillBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalBackfillBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalBackfillBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalBackfillBundleAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: RegionalBackfillBundle, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class FlaggedRegionalBackfillBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalBackfillBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalBackfillBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalBackfillBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalBackfillBundleEngine:
    """Runs the regional backfill bundle steps in order and keeps a trace of each."""

    steps: list[RegionalBackfillBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalBackfillBundle) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalBackfillBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_backfill_bundle_engine(flags: Registry) -> RegionalBackfillBundleEngine:
    return RegionalBackfillBundleEngine(
        steps=[CapRegionalBackfillBundleAdjuster(cap=35176.0), SegmentRegionalBackfillBundleAdjuster(factors={"north": 0.73}), RoundingRegionalBackfillBundleAdjuster(step=0.05), RegionalBackfillBundleAccuracyOffsetAdjuster(weight=1.38), FlaggedRegionalBackfillBundleAdjuster(flags=flags, flag="regional-backfill-bundle-lenient", percent=8.6), TieredRegionalBackfillBundleAdjuster(bounds=[2562.0, 2802.0, 8556.0], rates=[1.01, 1.04, 0.99])],
        trace=[],
        floor=3.6,
        ceiling=23984.5,
    )


def merge_regional_backfill_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_backfill_bundle(score: float) -> str:
    """Names the band a regional backfill bundle score falls in."""
    if score < 30.8:
        return "critical"
    if score < 34.9:
        return "minimal"
    if score < 71.1:
        return "elevated"
    if score < 88.5:
        return "low"
    return "ok"
