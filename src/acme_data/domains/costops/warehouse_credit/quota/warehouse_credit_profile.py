"""Warehouse credit profiles: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditProfileStatus(StrEnum):
    """Where a warehouse credit profile is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WarehouseCreditProfile:
    """A warehouse credit profile as the warehouse credit team keeps it."""

    code: str
    name: str
    dataset_id: str
    reviewer: str
    timezone: str
    region: str
    tags: list[str]
    updated_at: int
    status: WarehouseCreditProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditProfileStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditProfileStatus) -> bool:
        match self.status:
            case WarehouseCreditProfileStatus.IDLE:
                return next_ == WarehouseCreditProfileStatus.STOPPED
            case WarehouseCreditProfileStatus.WARMING:
                match next_:
                    case WarehouseCreditProfileStatus.READY | WarehouseCreditProfileStatus.STOPPED:
                        return True
                return False
            case WarehouseCreditProfileStatus.READY:
                match next_:
                    case WarehouseCreditProfileStatus.DRAINING | WarehouseCreditProfileStatus.STOPPED:
                        return True
                return False
            case WarehouseCreditProfileStatus.DRAINING:
                return next_ == WarehouseCreditProfileStatus.STOPPED
        return False

    def move_to(self, next_: WarehouseCreditProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> WarehouseCreditProfile:
        return WarehouseCreditProfile(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            timezone=self.timezone,
            region=self.region,
            tags=self.tags,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_warehouse_credit_profile(code: str, name: str) -> WarehouseCreditProfile:
    """Starts a warehouse credit profile in status idle."""
    return WarehouseCreditProfile(
        code=code,
        name=name,
        dataset_id="",
        reviewer="",
        timezone="",
        region="",
        tags=[],
        updated_at=0,
        status=WarehouseCreditProfileStatus.IDLE,
    )


class WarehouseCreditProfileStore(Protocol):
    """Keeps warehouse credit profiles by code."""

    def find(self, code: str) -> WarehouseCreditProfile | None: ...

    def save(self, item: WarehouseCreditProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditProfile]: ...


@dataclass
class MemoryWarehouseCreditProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditProfile]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditProfile) -> None:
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

    def list(self) -> list[WarehouseCreditProfile]:
        out: list[WarehouseCreditProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_profile_store() -> WarehouseCreditProfileStore:
    return MemoryWarehouseCreditProfileStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditProfileStore
    entries: dict[str, WarehouseCreditProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditProfile]:
        return self.inner.list()


def new_cached_warehouse_credit_profile_store(
    inner: MemoryWarehouseCreditProfileStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditProfileStore:
    return CachedWarehouseCreditProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditProfileQuery:
    """Selects warehouse credit profiles. Empty fields match all."""

    region: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditProfile]) -> list[WarehouseCreditProfile]:
        matched: list[WarehouseCreditProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_profiles(
    store: WarehouseCreditProfileStore,
    query: WarehouseCreditProfileQuery,
) -> list[WarehouseCreditProfile]:
    return query.apply(store.list())


class WarehouseCreditProfileModifier(Protocol):
    """One step of the warehouse credit profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditProfile, value: float) -> float: ...


@dataclass
class MinimumWarehouseCreditProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WarehouseCreditProfileUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: WarehouseCreditProfile, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredWarehouseCreditProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WarehouseCreditProfileEngine:
    """Runs the warehouse credit profile steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditProfileModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WarehouseCreditProfile) -> float:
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

    def evaluate_all(self, items: list[WarehouseCreditProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_warehouse_credit_profile_engine() -> WarehouseCreditProfileEngine:
    return WarehouseCreditProfileEngine(
        steps=[MinimumWarehouseCreditProfileAdjuster(minimum=43.7), WarehouseCreditProfileUpdatedAtOffsetAdjuster(weight=0.77), TieredWarehouseCreditProfileAdjuster(bounds=[2947.0, 5321.0, 6269.0, 8402.0], rates=[0.88, 1.19, 1.05, 0.87])],
        trace=[],
        floor=3.1,
        ceiling=49702.0,
    )


@dataclass
class WarehouseCreditProfileReport:
    """Totals of warehouse credit profiles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_warehouse_credit_profile_report(
    title: str,
    items: list[WarehouseCreditProfile],
    clock: Clock,
) -> WarehouseCreditProfileReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_warehouse_credit_profile(score: float) -> str:
    """Names the band a warehouse credit profile score falls in."""
    if score < 5.3:
        return "ok"
    if score < 45.5:
        return "critical"
    return "low"
