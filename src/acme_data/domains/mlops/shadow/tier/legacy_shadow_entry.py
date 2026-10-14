"""Legacy shadow entries: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyShadowEntryStatus(StrEnum):
    """Where a legacy shadow entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyShadowEntry:
    """The record of a legacy shadow entry and its current status."""

    code: str
    name: str
    expires_at: int
    discount: float
    attributes: dict[str, str]
    title: str
    limit: int
    duration_minutes: int
    status: LegacyShadowEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyShadowEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyShadowEntryStatus) -> bool:
        match self.status:
            case LegacyShadowEntryStatus.PROPOSED:
                return next_ == LegacyShadowEntryStatus.WITHDRAWN
            case LegacyShadowEntryStatus.APPROVED:
                return next_ == LegacyShadowEntryStatus.WITHDRAWN
            case LegacyShadowEntryStatus.REJECTED:
                match next_:
                    case LegacyShadowEntryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyShadowEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy shadow entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'legacy shadow entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.duration_minutes) + self.discount, 2)

    def copy(self) -> LegacyShadowEntry:
        return LegacyShadowEntry(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            discount=self.discount,
            attributes=self.attributes,
            title=self.title,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_shadow_entry(code: str, name: str) -> LegacyShadowEntry:
    """Starts a legacy shadow entry in status proposed."""
    return LegacyShadowEntry(
        code=code,
        name=name,
        expires_at=0,
        discount=0.0,
        attributes={},
        title="",
        limit=0,
        duration_minutes=0,
        status=LegacyShadowEntryStatus.PROPOSED,
    )


class LegacyShadowEntryStore(Protocol):
    """Keeps legacy shadow entries by code."""

    def find(self, code: str) -> LegacyShadowEntry | None: ...

    def save(self, item: LegacyShadowEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyShadowEntry]: ...


@dataclass
class MemoryLegacyShadowEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyShadowEntry]
    order: list[str]

    def find(self, code: str) -> LegacyShadowEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyShadowEntry) -> None:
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

    def list(self) -> list[LegacyShadowEntry]:
        out: list[LegacyShadowEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_shadow_entry_store() -> LegacyShadowEntryStore:
    return MemoryLegacyShadowEntryStore(items={}, order=[])


@dataclass
class CachedLegacyShadowEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyShadowEntryStore
    entries: dict[str, LegacyShadowEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyShadowEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyShadowEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyShadowEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyShadowEntry]:
        return self.inner.list()


def new_cached_legacy_shadow_entry_store(
    inner: MemoryLegacyShadowEntryStore,
    ttl: int,
    clock: Clock,
) -> LegacyShadowEntryStore:
    return CachedLegacyShadowEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyShadowEntryQuery:
    """Selects legacy shadow entries. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyShadowEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyShadowEntry]) -> list[LegacyShadowEntry]:
        matched: list[LegacyShadowEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_shadow_entries(
    store: LegacyShadowEntryStore,
    query: LegacyShadowEntryQuery,
) -> list[LegacyShadowEntry]:
    return query.apply(store.list())


class LegacyShadowEntryModifier(Protocol):
    """One step of the legacy shadow entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyShadowEntry, value: float) -> float: ...


@dataclass
class LegacyShadowEntryExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: LegacyShadowEntry, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumLegacyShadowEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyShadowEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyShadowEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyShadowEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyShadowEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyShadowEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLegacyShadowEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyShadowEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyShadowEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyShadowEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyShadowEntryEngine:
    """Runs the legacy shadow entry steps in order and keeps a trace of each."""

    steps: list[LegacyShadowEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyShadowEntry) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[LegacyShadowEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_shadow_entry_engine(flags: Registry) -> LegacyShadowEntryEngine:
    return LegacyShadowEntryEngine(
        steps=[LegacyShadowEntryExpiresAtOffsetAdjuster(weight=1.14), MinimumLegacyShadowEntryAdjuster(minimum=10.7), CapLegacyShadowEntryAdjuster(cap=28696.0), PercentLegacyShadowEntryAdjuster(percent=23.8), RoundingLegacyShadowEntryAdjuster(step=1.0), FlaggedLegacyShadowEntryAdjuster(flags=flags, flag="legacy-shadow-entry-regional", percent=7.7)],
        trace=[],
        floor=0.8,
        ceiling=97066.0,
    )


@dataclass
class LegacyShadowEntryView:
    """How screens and exports show a legacy shadow entry."""

    code: str
    name: str
    expires_at_text: str
    discount_text: str
    title: str
    limit: str
    duration_minutes: str
    status_label: str


def to_legacy_shadow_entry_view(item: LegacyShadowEntry) -> LegacyShadowEntryView:
    return LegacyShadowEntryView(
        code=item.code,
        name=truncate(item.name, 40),
        expires_at_text=str(item.expires_at),
        discount_text=format(item.discount, ".2f"),
        title=item.title,
        limit=str(item.limit),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_shadow_entry_views(items: list[LegacyShadowEntry]) -> list[LegacyShadowEntryView]:
    views: list[LegacyShadowEntryView] = []
    for item in items:
        views.append(to_legacy_shadow_entry_view(item))
    return views


def sum_legacy_shadow_entry_view(view: LegacyShadowEntryView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_discount = float(view.discount_text)
    parsed_limit = int(view.limit)
    return float(parsed_expires_at) + parsed_discount + float(parsed_limit)


@dataclass
class LegacyShadowEntryReport:
    """Totals of legacy shadow entries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_legacy_shadow_entry_report(
    title: str,
    items: list[LegacyShadowEntry],
    clock: Clock,
) -> LegacyShadowEntryReport:
    groups: dict[str, list[LegacyShadowEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyShadowEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return LegacyShadowEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_shadow_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94075.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94075.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_shadow_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
