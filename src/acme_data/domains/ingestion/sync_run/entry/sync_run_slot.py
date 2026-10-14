"""Sync run slots: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunSlotStatus(StrEnum):
    """Where a sync run slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SyncRunSlot:
    """A sync run slot as the sync run team keeps it."""

    code: str
    label: str
    capacity: int
    currency: str
    partition: str
    contact_email: str
    status: SyncRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SyncRunSlotStatus) -> bool:
        match self.status:
            case SyncRunSlotStatus.PLANNED:
                return next_ == SyncRunSlotStatus.SCHEDULED
            case SyncRunSlotStatus.SCHEDULED:
                match next_:
                    case SyncRunSlotStatus.IN_PROGRESS | SyncRunSlotStatus.COMPLETED:
                        return True
                return False
            case SyncRunSlotStatus.IN_PROGRESS:
                return next_ == SyncRunSlotStatus.CANCELLED
            case SyncRunSlotStatus.COMPLETED:
                match next_:
                    case SyncRunSlotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'sync run slot'} {self.code}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> SyncRunSlot:
        return SyncRunSlot(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            currency=self.currency,
            partition=self.partition,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_sync_run_slot(code: str, label: str) -> SyncRunSlot:
    """Starts a sync run slot in status planned."""
    return SyncRunSlot(
        code=code,
        label=label,
        capacity=0,
        currency="",
        partition="",
        contact_email="",
        status=SyncRunSlotStatus.PLANNED,
    )


class SyncRunSlotStore(Protocol):
    """Keeps sync run slots by code."""

    def find(self, code: str) -> SyncRunSlot | None: ...

    def save(self, item: SyncRunSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunSlot]: ...


@dataclass
class MemorySyncRunSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunSlot]
    order: list[str]

    def find(self, code: str) -> SyncRunSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunSlot) -> None:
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

    def list(self) -> list[SyncRunSlot]:
        out: list[SyncRunSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_slot_store() -> SyncRunSlotStore:
    return MemorySyncRunSlotStore(items={}, order=[])


@dataclass
class CachedSyncRunSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunSlotStore
    entries: dict[str, SyncRunSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunSlot]:
        return self.inner.list()


def new_cached_sync_run_slot_store(inner: MemorySyncRunSlotStore, ttl: int, clock: Clock) -> SyncRunSlotStore:
    return CachedSyncRunSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunSlotQuery:
    """Selects sync run slots. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunSlot]) -> list[SyncRunSlot]:
        matched: list[SyncRunSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_slots(store: SyncRunSlotStore, query: SyncRunSlotQuery) -> list[SyncRunSlot]:
    return query.apply(store.list())


class SyncRunSlotAdjuster(Protocol):
    """One step of the sync run slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunSlot, value: float) -> float: ...


@dataclass
class TieredSyncRunSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSyncRunSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSyncRunSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SyncRunSlotCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: SyncRunSlot, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class FlaggedSyncRunSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSyncRunSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SyncRunSlotEngine:
    """Runs the sync run slot steps in order and keeps a trace of each."""

    steps: list[SyncRunSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunSlot) -> float:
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

    def evaluate_all(self, items: list[SyncRunSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_slot_engine(flags: Registry) -> SyncRunSlotEngine:
    return SyncRunSlotEngine(
        steps=[TieredSyncRunSlotAdjuster(bounds=[806.0, 1194.0, 3140.0], rates=[0.81, 0.95, 0.83]), PercentSyncRunSlotAdjuster(percent=24.7), MinimumSyncRunSlotAdjuster(minimum=10.8), SyncRunSlotCapacityOffsetAdjuster(weight=1.48), FlaggedSyncRunSlotAdjuster(flags=flags, flag="sync-run-slot-default", percent=-1.2), CapSyncRunSlotAdjuster(cap=39326.0)],
        trace=[],
        floor=1.8,
        ceiling=82574.7,
    )


@dataclass
class SyncRunSlotReport:
    """Totals of sync run slots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_sync_run_slot_report(title: str, items: list[SyncRunSlot], clock: Clock) -> SyncRunSlotReport:
    groups: dict[str, list[SyncRunSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SyncRunSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SyncRunSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def sync_run_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_sync_run_slot(score: float) -> str:
    """Names the band a sync run slot score falls in."""
    if score < 27.7:
        return "watch"
    if score < 43.1:
        return "low"
    if score < 82.5:
        return "high"
    return "ok"


def sync_run_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def sync_run_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20776.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20776.0:
            break
        spent += amount
        accepted += 1
    return accepted
