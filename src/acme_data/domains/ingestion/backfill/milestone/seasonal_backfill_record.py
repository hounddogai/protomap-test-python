"""Seasonal backfill records: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalBackfillRecordStatus(StrEnum):
    """Where a seasonal backfill record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalBackfillRecord:
    """One seasonal backfill record, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    ends_at: int
    owner_id: str
    created_at: int
    maximum: float
    status: SeasonalBackfillRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBackfillRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalBackfillRecordStatus) -> bool:
        match self.status:
            case SeasonalBackfillRecordStatus.PROPOSED:
                match next_:
                    case SeasonalBackfillRecordStatus.APPROVED:
                        return True
                return False
            case SeasonalBackfillRecordStatus.APPROVED:
                match next_:
                    case SeasonalBackfillRecordStatus.REJECTED | SeasonalBackfillRecordStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalBackfillRecordStatus.REJECTED:
                match next_:
                    case SeasonalBackfillRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalBackfillRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal backfill record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(float(self.ends_at) + self.maximum, 2)

    def copy(self) -> SeasonalBackfillRecord:
        return SeasonalBackfillRecord(
            code=self.code,
            label=self.label,
            archived=self.archived,
            ends_at=self.ends_at,
            owner_id=self.owner_id,
            created_at=self.created_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_backfill_record(code: str, label: str) -> SeasonalBackfillRecord:
    """Starts a seasonal backfill record in status proposed."""
    return SeasonalBackfillRecord(
        code=code,
        label=label,
        archived=False,
        ends_at=0,
        owner_id="",
        created_at=0,
        maximum=0.0,
        status=SeasonalBackfillRecordStatus.PROPOSED,
    )


class SeasonalBackfillRecordStore(Protocol):
    """Keeps seasonal backfill records by code."""

    def find(self, code: str) -> SeasonalBackfillRecord | None: ...

    def save(self, item: SeasonalBackfillRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalBackfillRecord]: ...


@dataclass
class MemorySeasonalBackfillRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalBackfillRecord]
    order: list[str]

    def find(self, code: str) -> SeasonalBackfillRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalBackfillRecord) -> None:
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

    def list(self) -> list[SeasonalBackfillRecord]:
        out: list[SeasonalBackfillRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_backfill_record_store() -> SeasonalBackfillRecordStore:
    return MemorySeasonalBackfillRecordStore(items={}, order=[])


@dataclass
class CachedSeasonalBackfillRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalBackfillRecordStore
    entries: dict[str, SeasonalBackfillRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalBackfillRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalBackfillRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalBackfillRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalBackfillRecord]:
        return self.inner.list()


def new_cached_seasonal_backfill_record_store(
    inner: MemorySeasonalBackfillRecordStore,
    ttl: int,
    clock: Clock,
) -> SeasonalBackfillRecordStore:
    return CachedSeasonalBackfillRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalBackfillRecordQuery:
    """Selects seasonal backfill records. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalBackfillRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalBackfillRecord]) -> list[SeasonalBackfillRecord]:
        matched: list[SeasonalBackfillRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_backfill_records(
    store: SeasonalBackfillRecordStore,
    query: SeasonalBackfillRecordQuery,
) -> list[SeasonalBackfillRecord]:
    return query.apply(store.list())


class SeasonalBackfillRecordModifier(Protocol):
    """One step of the seasonal backfill record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalBackfillRecord, value: float) -> float: ...


@dataclass
class MinimumSeasonalBackfillRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalBackfillRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalBackfillRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalBackfillRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalBackfillRecordEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: SeasonalBackfillRecord, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class FlaggedSeasonalBackfillRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalBackfillRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalBackfillRecordEngine:
    """Runs the seasonal backfill record steps in order and keeps a trace of each."""

    steps: list[SeasonalBackfillRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalBackfillRecord) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalBackfillRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_backfill_record_engine(flags: Registry) -> SeasonalBackfillRecordEngine:
    return SeasonalBackfillRecordEngine(
        steps=[MinimumSeasonalBackfillRecordAdjuster(minimum=19.2), TieredSeasonalBackfillRecordAdjuster(bounds=[2990.0, 3074.0], rates=[0.89, 1.2]), SeasonalBackfillRecordEndsAtOffsetAdjuster(weight=0.77), FlaggedSeasonalBackfillRecordAdjuster(flags=flags, flag="seasonal-backfill-record-lenient", percent=-8.9)],
        trace=[],
        floor=0.8,
        ceiling=61072.5,
    )


@dataclass
class SeasonalBackfillRecordReport:
    """Totals of seasonal backfill records by label."""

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


def build_seasonal_backfill_record_report(
    title: str,
    items: list[SeasonalBackfillRecord],
    clock: Clock,
) -> SeasonalBackfillRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalBackfillRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_seasonal_backfill_record(score: float) -> str:
    """Names the band a seasonal backfill record score falls in."""
    if score < 8.0:
        return "medium"
    if score < 28.2:
        return "ok"
    if score < 74.0:
        return "high"
    return "critical"


def seasonal_backfill_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30092.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30092.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_backfill_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
