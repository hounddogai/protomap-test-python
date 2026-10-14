"""Legacy measure entries: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_schedule.fallback_join_path_tier import (
    FallbackJoinPathTier,
    fallback_join_path_tier_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyMeasureEntryStatus(StrEnum):
    """Where a legacy measure entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyMeasureEntry:
    """A legacy measure entry. Its code is unique within a tenant."""

    code: str
    title: str
    timezone: str
    bytes_scanned: int
    attributes: dict[str, str]
    version: int
    pinned: bool
    schema_version: int
    status: LegacyMeasureEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMeasureEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyMeasureEntryStatus) -> bool:
        match self.status:
            case LegacyMeasureEntryStatus.PLANNED:
                match next_:
                    case LegacyMeasureEntryStatus.SCHEDULED | LegacyMeasureEntryStatus.COMPLETED:
                        return True
                return False
            case LegacyMeasureEntryStatus.SCHEDULED:
                return next_ == LegacyMeasureEntryStatus.IN_PROGRESS
            case LegacyMeasureEntryStatus.IN_PROGRESS:
                return next_ == LegacyMeasureEntryStatus.COMPLETED or next_ == LegacyMeasureEntryStatus.CANCELLED
            case LegacyMeasureEntryStatus.COMPLETED:
                match next_:
                    case LegacyMeasureEntryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMeasureEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy measure entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'legacy measure entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.schema_version) * float(self.version), 2)

    def copy(self) -> LegacyMeasureEntry:
        return LegacyMeasureEntry(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            attributes=self.attributes,
            version=self.version,
            pinned=self.pinned,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_measure_entry(code: str, title: str) -> LegacyMeasureEntry:
    """Starts a legacy measure entry in status planned."""
    return LegacyMeasureEntry(
        code=code,
        title=title,
        timezone="",
        bytes_scanned=0,
        attributes={},
        version=0,
        pinned=False,
        schema_version=0,
        status=LegacyMeasureEntryStatus.PLANNED,
    )


class LegacyMeasureEntryStore(Protocol):
    """Keeps legacy measure entries by code."""

    def find(self, code: str) -> LegacyMeasureEntry | None: ...

    def save(self, item: LegacyMeasureEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMeasureEntry]: ...


@dataclass
class MemoryLegacyMeasureEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMeasureEntry]
    order: list[str]

    def find(self, code: str) -> LegacyMeasureEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMeasureEntry) -> None:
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

    def list(self) -> list[LegacyMeasureEntry]:
        out: list[LegacyMeasureEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_measure_entry_store() -> LegacyMeasureEntryStore:
    return MemoryLegacyMeasureEntryStore(items={}, order=[])


@dataclass
class CachedLegacyMeasureEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMeasureEntryStore
    entries: dict[str, LegacyMeasureEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMeasureEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMeasureEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMeasureEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMeasureEntry]:
        return self.inner.list()


def new_cached_legacy_measure_entry_store(
    inner: MemoryLegacyMeasureEntryStore,
    ttl: int,
    clock: Clock,
) -> LegacyMeasureEntryStore:
    return CachedLegacyMeasureEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMeasureEntryQuery:
    """Selects legacy measure entries. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMeasureEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMeasureEntry]) -> list[LegacyMeasureEntry]:
        matched: list[LegacyMeasureEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_measure_entries(
    store: LegacyMeasureEntryStore,
    query: LegacyMeasureEntryQuery,
) -> list[LegacyMeasureEntry]:
    return query.apply(store.list())


class LegacyMeasureEntryModifier(Protocol):
    """One step of the legacy measure entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMeasureEntry, value: float) -> float: ...


@dataclass
class TieredLegacyMeasureEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyMeasureEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyMeasureEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyMeasureEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleLegacyMeasureEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LegacyMeasureEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyMeasureEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyMeasureEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLegacyMeasureEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyMeasureEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyMeasureEntryEngine:
    """Runs the legacy measure entry steps in order and keeps a trace of each."""

    steps: list[LegacyMeasureEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyMeasureEntry) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[LegacyMeasureEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_measure_entry_engine() -> LegacyMeasureEntryEngine:
    return LegacyMeasureEntryEngine(
        steps=[TieredLegacyMeasureEntryAdjuster(bounds=[1615.0, 2137.0, 5250.0, 9594.0], rates=[0.82, 0.81, 0.95, 0.98]), MinimumLegacyMeasureEntryAdjuster(minimum=48.8), TitleLegacyMeasureEntryAdjuster(factors={"online": 0.87, "south": 0.96}), RoundingLegacyMeasureEntryAdjuster(step=0.05), PercentLegacyMeasureEntryAdjuster(percent=9.0)],
        trace=[],
        floor=1.2,
        ceiling=26478.8,
    )


@dataclass
class LegacyMeasureEntryView:
    """How screens and exports show a legacy measure entry."""

    code: str
    title: str
    timezone: str
    bytes_scanned: str
    version: str
    pinned_text: str
    schema_version: str
    status_label: str


def to_legacy_measure_entry_view(item: LegacyMeasureEntry) -> LegacyMeasureEntryView:
    return LegacyMeasureEntryView(
        code=truncate(item.code, 64),
        title=item.title,
        timezone=truncate(item.timezone, 40),
        bytes_scanned=str(item.bytes_scanned),
        version=str(item.version),
        pinned_text=f"{item.pinned}",
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_measure_entry_views(items: list[LegacyMeasureEntry]) -> list[LegacyMeasureEntryView]:
    views: list[LegacyMeasureEntryView] = []
    for item in items:
        views.append(to_legacy_measure_entry_view(item))
    return views


def sum_legacy_measure_entry_view(view: LegacyMeasureEntryView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_version = int(view.version)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_bytes_scanned) + float(parsed_version) + float(parsed_schema_version)


def legacy_measure_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_measure_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-measure-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_join_path_tiers_for_entry(items: list[FallbackJoinPathTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_legacy_measure_entries_from_tier(items: list[FallbackJoinPathTier]) -> list[LegacyMeasureEntry]:
    out: list[LegacyMeasureEntry] = []
    for item in items:
        derived = new_legacy_measure_entry(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_legacy_measure_entry(item: LegacyMeasureEntry) -> float:
    return fallback_join_path_tier_weight(9, True)
