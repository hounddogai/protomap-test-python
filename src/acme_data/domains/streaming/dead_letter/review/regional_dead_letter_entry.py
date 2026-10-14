"""Regional dead letter entries: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.proposal.legacy_topic_tier import (
    LegacyTopicTier,
    normalize_legacy_topic_tier_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalDeadLetterEntryStatus(StrEnum):
    """Where a regional dead letter entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalDeadLetterEntry:
    """A regional dead letter entry. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    region: str
    pinned: bool
    name: str
    starts_at: int
    dataset_id: str
    updated_at: int
    batch_size: int
    status: RegionalDeadLetterEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDeadLetterEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalDeadLetterEntryStatus) -> bool:
        match self.status:
            case RegionalDeadLetterEntryStatus.PROPOSED:
                match next_:
                    case RegionalDeadLetterEntryStatus.APPROVED | RegionalDeadLetterEntryStatus.WITHDRAWN:
                        return True
                return False
            case RegionalDeadLetterEntryStatus.APPROVED:
                return next_ == RegionalDeadLetterEntryStatus.REJECTED or next_ == RegionalDeadLetterEntryStatus.WITHDRAWN
            case RegionalDeadLetterEntryStatus.REJECTED:
                match next_:
                    case RegionalDeadLetterEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDeadLetterEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional dead letter entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'regional dead letter entry'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.starts_at) * float(self.batch_size), 2)

    def copy(self) -> RegionalDeadLetterEntry:
        return RegionalDeadLetterEntry(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            region=self.region,
            pinned=self.pinned,
            name=self.name,
            starts_at=self.starts_at,
            dataset_id=self.dataset_id,
            updated_at=self.updated_at,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_dead_letter_entry(code: str, title: str) -> RegionalDeadLetterEntry:
    """Starts a regional dead letter entry in status proposed."""
    return RegionalDeadLetterEntry(
        code=code,
        title=title,
        quantity=0,
        region="",
        pinned=False,
        name="",
        starts_at=0,
        dataset_id="",
        updated_at=0,
        batch_size=0,
        status=RegionalDeadLetterEntryStatus.PROPOSED,
    )


class RegionalDeadLetterEntryStore(Protocol):
    """Keeps regional dead letter entries by code."""

    def find(self, code: str) -> RegionalDeadLetterEntry | None: ...

    def save(self, item: RegionalDeadLetterEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDeadLetterEntry]: ...


@dataclass
class MemoryRegionalDeadLetterEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDeadLetterEntry]
    order: list[str]

    def find(self, code: str) -> RegionalDeadLetterEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDeadLetterEntry) -> None:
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

    def list(self) -> list[RegionalDeadLetterEntry]:
        out: list[RegionalDeadLetterEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_dead_letter_entry_store() -> RegionalDeadLetterEntryStore:
    return MemoryRegionalDeadLetterEntryStore(items={}, order=[])


@dataclass
class CachedRegionalDeadLetterEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDeadLetterEntryStore
    entries: dict[str, RegionalDeadLetterEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDeadLetterEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDeadLetterEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDeadLetterEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDeadLetterEntry]:
        return self.inner.list()


def new_cached_regional_dead_letter_entry_store(
    inner: MemoryRegionalDeadLetterEntryStore,
    ttl: int,
    clock: Clock,
) -> RegionalDeadLetterEntryStore:
    return CachedRegionalDeadLetterEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDeadLetterEntryQuery:
    """Selects regional dead letter entries. Empty fields match all."""

    region: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDeadLetterEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDeadLetterEntry]) -> list[RegionalDeadLetterEntry]:
        matched: list[RegionalDeadLetterEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_dead_letter_entries(
    store: RegionalDeadLetterEntryStore,
    query: RegionalDeadLetterEntryQuery,
) -> list[RegionalDeadLetterEntry]:
    return query.apply(store.list())


class RegionalDeadLetterEntryAdjuster(Protocol):
    """One step of the regional dead letter entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalDeadLetterEntry, value: float) -> float: ...


@dataclass
class MinimumRegionalDeadLetterEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalDeadLetterEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalDeadLetterEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalDeadLetterEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRegionalDeadLetterEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalDeadLetterEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalDeadLetterEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalDeadLetterEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalDeadLetterEntryUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: RegionalDeadLetterEntry, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RegionalDeadLetterEntryEngine:
    """Runs the regional dead letter entry steps in order and keeps a trace of each."""

    steps: list[RegionalDeadLetterEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalDeadLetterEntry) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[RegionalDeadLetterEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_dead_letter_entry_engine() -> RegionalDeadLetterEntryEngine:
    return RegionalDeadLetterEntryEngine(
        steps=[MinimumRegionalDeadLetterEntryAdjuster(minimum=24.5), TieredRegionalDeadLetterEntryAdjuster(bounds=[1602.0, 3590.0, 6636.0], rates=[0.98, 1.17, 0.93]), PercentRegionalDeadLetterEntryAdjuster(percent=-11.0), RoundingRegionalDeadLetterEntryAdjuster(step=0.1), RegionalDeadLetterEntryUpdatedAtOffsetAdjuster(weight=0.59)],
        trace=[],
        floor=1.5,
        ceiling=8336.4,
    )


@dataclass
class RegionalDeadLetterEntryReport:
    """Totals of regional dead letter entries by region."""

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


def build_regional_dead_letter_entry_report(
    title: str,
    items: list[RegionalDeadLetterEntry],
    clock: Clock,
) -> RegionalDeadLetterEntryReport:
    groups: dict[str, list[RegionalDeadLetterEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalDeadLetterEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RegionalDeadLetterEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_dead_letter_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_dead_letter_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_dead_letter_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_legacy_topic_tiers_for_entry(items: list[LegacyTopicTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_regional_dead_letter_entries_from_tier(items: list[LegacyTopicTier]) -> list[RegionalDeadLetterEntry]:
    out: list[RegionalDeadLetterEntry] = []
    for item in items:
        derived = new_regional_dead_letter_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_regional_dead_letter_entry(item: RegionalDeadLetterEntry) -> str:
    return normalize_legacy_topic_tier_code(item.code)
