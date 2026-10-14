"""Fallback storage tier ledgers: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackStorageTierLedgerStatus(StrEnum):
    """Where a fallback storage tier ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackStorageTierLedger:
    """The record of a fallback storage tier ledger and its current status."""

    code: str
    name: str
    channel: str
    model_id: str
    unit: str
    timezone: str
    minimum: float
    segment: str
    status: FallbackStorageTierLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStorageTierLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackStorageTierLedgerStatus) -> bool:
        match self.status:
            case FallbackStorageTierLedgerStatus.DRAFT:
                return next_ == FallbackStorageTierLedgerStatus.ACTIVE
            case FallbackStorageTierLedgerStatus.PENDING:
                match next_:
                    case FallbackStorageTierLedgerStatus.SUSPENDED:
                        return True
                return False
            case FallbackStorageTierLedgerStatus.ACTIVE:
                match next_:
                    case FallbackStorageTierLedgerStatus.SUSPENDED:
                        return True
                return False
            case FallbackStorageTierLedgerStatus.SUSPENDED:
                match next_:
                    case FallbackStorageTierLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackStorageTierLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback storage tier ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.minimum

    def copy(self) -> FallbackStorageTierLedger:
        return FallbackStorageTierLedger(
            code=self.code,
            name=self.name,
            channel=self.channel,
            model_id=self.model_id,
            unit=self.unit,
            timezone=self.timezone,
            minimum=self.minimum,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_storage_tier_ledger(code: str, name: str) -> FallbackStorageTierLedger:
    """Starts a fallback storage tier ledger in status draft."""
    return FallbackStorageTierLedger(
        code=code,
        name=name,
        channel="",
        model_id="",
        unit="",
        timezone="",
        minimum=0.0,
        segment="",
        status=FallbackStorageTierLedgerStatus.DRAFT,
    )


class FallbackStorageTierLedgerStore(Protocol):
    """Keeps fallback storage tier ledgers by code."""

    def find(self, code: str) -> FallbackStorageTierLedger | None: ...

    def save(self, item: FallbackStorageTierLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStorageTierLedger]: ...


@dataclass
class MemoryFallbackStorageTierLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStorageTierLedger]
    order: list[str]

    def find(self, code: str) -> FallbackStorageTierLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStorageTierLedger) -> None:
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

    def list(self) -> list[FallbackStorageTierLedger]:
        out: list[FallbackStorageTierLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_storage_tier_ledger_store() -> FallbackStorageTierLedgerStore:
    return MemoryFallbackStorageTierLedgerStore(items={}, order=[])


@dataclass
class CachedFallbackStorageTierLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStorageTierLedgerStore
    entries: dict[str, FallbackStorageTierLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStorageTierLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStorageTierLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStorageTierLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStorageTierLedger]:
        return self.inner.list()


def new_cached_fallback_storage_tier_ledger_store(
    inner: MemoryFallbackStorageTierLedgerStore,
    ttl: int,
    clock: Clock,
) -> FallbackStorageTierLedgerStore:
    return CachedFallbackStorageTierLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStorageTierLedgerQuery:
    """Selects fallback storage tier ledgers. Empty fields match all."""

    channel: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStorageTierLedger) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStorageTierLedger]) -> list[FallbackStorageTierLedger]:
        matched: list[FallbackStorageTierLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_storage_tier_ledgers(
    store: FallbackStorageTierLedgerStore,
    query: FallbackStorageTierLedgerQuery,
) -> list[FallbackStorageTierLedger]:
    return query.apply(store.list())


class FallbackStorageTierLedgerStep(Protocol):
    """One step of the fallback storage tier ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStorageTierLedger, value: float) -> float: ...


@dataclass
class FlaggedFallbackStorageTierLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackStorageTierLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackStorageTierLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackStorageTierLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackStorageTierLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackStorageTierLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackStorageTierLedgerEngine:
    """Runs the fallback storage tier ledger steps in order and keeps a trace of each."""

    steps: list[FallbackStorageTierLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackStorageTierLedger) -> float:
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

    def evaluate_all(self, items: list[FallbackStorageTierLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_storage_tier_ledger_engine(flags: Registry) -> FallbackStorageTierLedgerEngine:
    return FallbackStorageTierLedgerEngine(
        steps=[FlaggedFallbackStorageTierLedgerAdjuster(flags=flags, flag="fallback-storage-tier-ledger-scheduled", percent=-7.3), RoundingFallbackStorageTierLedgerAdjuster(step=0.1), TieredFallbackStorageTierLedgerAdjuster(bounds=[916.0, 4289.0, 9822.0], rates=[1.14, 1.17, 1.12])],
        trace=[],
        floor=2.8,
        ceiling=29746.4,
    )


@dataclass
class FallbackStorageTierLedgerView:
    """How screens and exports show a fallback storage tier ledger."""

    code_text: str
    name: str
    channel: str
    model_id_text: str
    unit: str
    timezone: str
    minimum: str
    segment: str
    status_label: str


def to_fallback_storage_tier_ledger_view(item: FallbackStorageTierLedger) -> FallbackStorageTierLedgerView:
    return FallbackStorageTierLedgerView(
        code_text=item.code,
        name=item.name,
        channel=item.channel,
        model_id_text=item.model_id,
        unit=truncate(item.unit, 80),
        timezone=item.timezone,
        minimum=format(item.minimum, ".2f"),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_storage_tier_ledger_views(
    items: list[FallbackStorageTierLedger],
) -> list[FallbackStorageTierLedgerView]:
    views: list[FallbackStorageTierLedgerView] = []
    for item in items:
        views.append(to_fallback_storage_tier_ledger_view(item))
    return views


def sum_fallback_storage_tier_ledger_view(view: FallbackStorageTierLedgerView) -> float:
    parsed_minimum = float(view.minimum)
    return parsed_minimum


@dataclass
class FallbackStorageTierLedgerReport:
    """Totals of fallback storage tier ledgers by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_fallback_storage_tier_ledger_report(
    title: str,
    items: list[FallbackStorageTierLedger],
    clock: Clock,
) -> FallbackStorageTierLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackStorageTierLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_storage_tier_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_fallback_storage_tier_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_fallback_storage_tier_ledger_code(code: str) -> str:
    """Puts a fallback storage tier ledger code in its canonical FSTL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSTL-"):
        return clean
    return f"FSTL-{clean.replace(' ', '-')}"


def classify_fallback_storage_tier_ledger(score: float) -> str:
    """Names the band a fallback storage tier ledger score falls in."""
    if score < 21.0:
        return "critical"
    if score < 68.9:
        return "high"
    if score < 73.1:
        return "watch"
    if score < 82.1:
        return "elevated"
    return "ok"
