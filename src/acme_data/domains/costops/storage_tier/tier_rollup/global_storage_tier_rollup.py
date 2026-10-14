"""Global storage tier rollups: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalStorageTierRollupStatus(StrEnum):
    """Where a global storage tier rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalStorageTierRollup:
    """A global storage tier rollup. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    cost: float
    unit: str
    status: GlobalStorageTierRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalStorageTierRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalStorageTierRollupStatus) -> bool:
        match self.status:
            case GlobalStorageTierRollupStatus.OPEN:
                match next_:
                    case GlobalStorageTierRollupStatus.IN_REVIEW | GlobalStorageTierRollupStatus.REOPENED:
                        return True
                return False
            case GlobalStorageTierRollupStatus.IN_REVIEW:
                match next_:
                    case GlobalStorageTierRollupStatus.ARCHIVED:
                        return True
                return False
            case GlobalStorageTierRollupStatus.RESOLVED:
                match next_:
                    case GlobalStorageTierRollupStatus.REOPENED | GlobalStorageTierRollupStatus.ARCHIVED:
                        return True
                return False
            case GlobalStorageTierRollupStatus.REOPENED:
                match next_:
                    case GlobalStorageTierRollupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalStorageTierRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global storage tier rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> GlobalStorageTierRollup:
        return GlobalStorageTierRollup(
            code=self.code,
            name=self.name,
            phone=self.phone,
            cost=self.cost,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_storage_tier_rollup(code: str, name: str) -> GlobalStorageTierRollup:
    """Starts a global storage tier rollup in status open."""
    return GlobalStorageTierRollup(
        code=code,
        name=name,
        phone="",
        cost=0.0,
        unit="",
        status=GlobalStorageTierRollupStatus.OPEN,
    )


class GlobalStorageTierRollupStore(Protocol):
    """Keeps global storage tier rollups by code."""

    def find(self, code: str) -> GlobalStorageTierRollup | None: ...

    def save(self, item: GlobalStorageTierRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalStorageTierRollup]: ...


@dataclass
class MemoryGlobalStorageTierRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalStorageTierRollup]
    order: list[str]

    def find(self, code: str) -> GlobalStorageTierRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalStorageTierRollup) -> None:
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

    def list(self) -> list[GlobalStorageTierRollup]:
        out: list[GlobalStorageTierRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_storage_tier_rollup_store() -> GlobalStorageTierRollupStore:
    return MemoryGlobalStorageTierRollupStore(items={}, order=[])


@dataclass
class CachedGlobalStorageTierRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalStorageTierRollupStore
    entries: dict[str, GlobalStorageTierRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalStorageTierRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalStorageTierRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalStorageTierRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalStorageTierRollup]:
        return self.inner.list()


def new_cached_global_storage_tier_rollup_store(
    inner: MemoryGlobalStorageTierRollupStore,
    ttl: int,
    clock: Clock,
) -> GlobalStorageTierRollupStore:
    return CachedGlobalStorageTierRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalStorageTierRollupQuery:
    """Selects global storage tier rollups. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalStorageTierRollup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalStorageTierRollup]) -> list[GlobalStorageTierRollup]:
        matched: list[GlobalStorageTierRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_storage_tier_rollups(
    store: GlobalStorageTierRollupStore,
    query: GlobalStorageTierRollupQuery,
) -> list[GlobalStorageTierRollup]:
    return query.apply(store.list())


class GlobalStorageTierRollupStep(Protocol):
    """One step of the global storage tier rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalStorageTierRollup, value: float) -> float: ...


@dataclass
class PercentGlobalStorageTierRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalStorageTierRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalStorageTierRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalStorageTierRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalStorageTierRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalStorageTierRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalStorageTierRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalStorageTierRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlobalStorageTierRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalStorageTierRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalStorageTierRollupCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: GlobalStorageTierRollup, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class GlobalStorageTierRollupEngine:
    """Runs the global storage tier rollup steps in order and keeps a trace of each."""

    steps: list[GlobalStorageTierRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalStorageTierRollup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalStorageTierRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_storage_tier_rollup_engine(flags: Registry) -> GlobalStorageTierRollupEngine:
    return GlobalStorageTierRollupEngine(
        steps=[PercentGlobalStorageTierRollupAdjuster(percent=20.7), MinimumGlobalStorageTierRollupAdjuster(minimum=49.5), FlaggedGlobalStorageTierRollupAdjuster(flags=flags, flag="global-storage-tier-rollup-default", percent=2.7), TieredGlobalStorageTierRollupAdjuster(bounds=[126.0, 2177.0, 5691.0, 7386.0], rates=[0.82, 1.16, 1.18, 0.93]), CapGlobalStorageTierRollupAdjuster(cap=6971.0), GlobalStorageTierRollupCostOffsetAdjuster(weight=1.22)],
        trace=[],
        floor=1.6,
        ceiling=95550.6,
    )


@dataclass
class GlobalStorageTierRollupReport:
    """Totals of global storage tier rollups by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_global_storage_tier_rollup_report(
    title: str,
    items: list[GlobalStorageTierRollup],
    clock: Clock,
) -> GlobalStorageTierRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalStorageTierRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_storage_tier_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def global_storage_tier_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_storage_tier_rollup(score: float) -> str:
    """Names the band a global storage tier rollup score falls in."""
    if score < 49.2:
        return "watch"
    if score < 70.6:
        return "high"
    if score < 86.8:
        return "minimal"
    return "ok"
