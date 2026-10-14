"""Seasonal partition plan entries: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalPartitionPlanEntryStatus(StrEnum):
    """Where a seasonal partition plan entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalPartitionPlanEntry:
    """One seasonal partition plan entry, with what the planners need to act on it."""

    code: str
    title: str
    column: str
    archived: bool
    bytes_scanned: int
    version: int
    status: SeasonalPartitionPlanEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPartitionPlanEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalPartitionPlanEntryStatus) -> bool:
        match self.status:
            case SeasonalPartitionPlanEntryStatus.PLANNED:
                return next_ == SeasonalPartitionPlanEntryStatus.SCHEDULED or next_ == SeasonalPartitionPlanEntryStatus.IN_PROGRESS
            case SeasonalPartitionPlanEntryStatus.SCHEDULED:
                match next_:
                    case SeasonalPartitionPlanEntryStatus.IN_PROGRESS | SeasonalPartitionPlanEntryStatus.CANCELLED:
                        return True
                return False
            case SeasonalPartitionPlanEntryStatus.IN_PROGRESS:
                match next_:
                    case SeasonalPartitionPlanEntryStatus.COMPLETED:
                        return True
                return False
            case SeasonalPartitionPlanEntryStatus.COMPLETED:
                match next_:
                    case SeasonalPartitionPlanEntryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalPartitionPlanEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal partition plan entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'seasonal partition plan entry'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.version) * float(self.bytes_scanned), 2)

    def copy(self) -> SeasonalPartitionPlanEntry:
        return SeasonalPartitionPlanEntry(
            code=self.code,
            title=self.title,
            column=self.column,
            archived=self.archived,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_partition_plan_entry(code: str, title: str) -> SeasonalPartitionPlanEntry:
    """Starts a seasonal partition plan entry in status planned."""
    return SeasonalPartitionPlanEntry(
        code=code,
        title=title,
        column="",
        archived=False,
        bytes_scanned=0,
        version=0,
        status=SeasonalPartitionPlanEntryStatus.PLANNED,
    )


class SeasonalPartitionPlanEntryStore(Protocol):
    """Keeps seasonal partition plan entries by code."""

    def find(self, code: str) -> SeasonalPartitionPlanEntry | None: ...

    def save(self, item: SeasonalPartitionPlanEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalPartitionPlanEntry]: ...


@dataclass
class MemorySeasonalPartitionPlanEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalPartitionPlanEntry]
    order: list[str]

    def find(self, code: str) -> SeasonalPartitionPlanEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalPartitionPlanEntry) -> None:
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

    def list(self) -> list[SeasonalPartitionPlanEntry]:
        out: list[SeasonalPartitionPlanEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_partition_plan_entry_store() -> SeasonalPartitionPlanEntryStore:
    return MemorySeasonalPartitionPlanEntryStore(items={}, order=[])


@dataclass
class CachedSeasonalPartitionPlanEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalPartitionPlanEntryStore
    entries: dict[str, SeasonalPartitionPlanEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalPartitionPlanEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalPartitionPlanEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalPartitionPlanEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalPartitionPlanEntry]:
        return self.inner.list()


def new_cached_seasonal_partition_plan_entry_store(
    inner: MemorySeasonalPartitionPlanEntryStore,
    ttl: int,
    clock: Clock,
) -> SeasonalPartitionPlanEntryStore:
    return CachedSeasonalPartitionPlanEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalPartitionPlanEntryQuery:
    """Selects seasonal partition plan entries. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalPartitionPlanEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalPartitionPlanEntry]) -> list[SeasonalPartitionPlanEntry]:
        matched: list[SeasonalPartitionPlanEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_partition_plan_entries(
    store: SeasonalPartitionPlanEntryStore,
    query: SeasonalPartitionPlanEntryQuery,
) -> list[SeasonalPartitionPlanEntry]:
    return query.apply(store.list())


class SeasonalPartitionPlanEntryStep(Protocol):
    """One step of the seasonal partition plan entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalPartitionPlanEntry, value: float) -> float: ...


@dataclass
class TieredSeasonalPartitionPlanEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalPartitionPlanEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSeasonalPartitionPlanEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalPartitionPlanEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalPartitionPlanEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalPartitionPlanEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalPartitionPlanEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalPartitionPlanEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalPartitionPlanEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalPartitionPlanEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSeasonalPartitionPlanEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalPartitionPlanEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalPartitionPlanEntryEngine:
    """Runs the seasonal partition plan entry steps in order and keeps a trace of each."""

    steps: list[SeasonalPartitionPlanEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalPartitionPlanEntry) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalPartitionPlanEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_partition_plan_entry_engine(flags: Registry) -> SeasonalPartitionPlanEntryEngine:
    return SeasonalPartitionPlanEntryEngine(
        steps=[TieredSeasonalPartitionPlanEntryAdjuster(bounds=[2189.0, 5069.0, 7770.0, 7855.0], rates=[0.98, 1.11, 1.08, 1.0]), FlaggedSeasonalPartitionPlanEntryAdjuster(flags=flags, flag="seasonal-partition-plan-entry-seasonal", percent=-8.9), RoundingSeasonalPartitionPlanEntryAdjuster(step=1.0), CapSeasonalPartitionPlanEntryAdjuster(cap=46552.0), PercentSeasonalPartitionPlanEntryAdjuster(percent=3.0), TitleSeasonalPartitionPlanEntryAdjuster(factors={"west": 1.35})],
        trace=[],
        floor=1.3,
        ceiling=87104.6,
    )


@dataclass
class SeasonalPartitionPlanEntryView:
    """How screens and exports show a seasonal partition plan entry."""

    code: str
    title: str
    column: str
    archived_text: str
    bytes_scanned_text: str
    version: str
    status_label: str


def to_seasonal_partition_plan_entry_view(item: SeasonalPartitionPlanEntry) -> SeasonalPartitionPlanEntryView:
    return SeasonalPartitionPlanEntryView(
        code=item.code,
        title=item.title,
        column=truncate(item.column, 40),
        archived_text=f"{item.archived}",
        bytes_scanned_text=str(item.bytes_scanned),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_partition_plan_entry_views(
    items: list[SeasonalPartitionPlanEntry],
) -> list[SeasonalPartitionPlanEntryView]:
    views: list[SeasonalPartitionPlanEntryView] = []
    for item in items:
        views.append(to_seasonal_partition_plan_entry_view(item))
    return views


def sum_seasonal_partition_plan_entry_view(view: SeasonalPartitionPlanEntryView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_version = int(view.version)
    return float(parsed_bytes_scanned) + float(parsed_version)


def probe_seasonal_partition_plan_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-partition-plan-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_partition_plan_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_seasonal_partition_plan_entry_code(code: str) -> str:
    """Puts a seasonal partition plan entry code in its canonical SPPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPPE-"):
        return clean
    return f"SPPE-{clean.replace(' ', '-')}"
