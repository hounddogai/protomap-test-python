"""Default profile ledgers: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultProfileLedgerStatus(StrEnum):
    """Where a default profile ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultProfileLedger:
    """The record of a default profile ledger and its current status."""

    code: str
    label: str
    reviewer: str
    starts_at: int
    channel: str
    priority: int
    drift: float
    amount: float
    created_at: int
    status: DefaultProfileLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultProfileLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultProfileLedgerStatus) -> bool:
        match self.status:
            case DefaultProfileLedgerStatus.IDLE:
                return next_ == DefaultProfileLedgerStatus.READY
            case DefaultProfileLedgerStatus.WARMING:
                return next_ == DefaultProfileLedgerStatus.DRAINING
            case DefaultProfileLedgerStatus.READY:
                return next_ == DefaultProfileLedgerStatus.STOPPED
            case DefaultProfileLedgerStatus.DRAINING:
                match next_:
                    case DefaultProfileLedgerStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultProfileLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default profile ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(float(self.starts_at) + self.amount, 2)

    def copy(self) -> DefaultProfileLedger:
        return DefaultProfileLedger(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            starts_at=self.starts_at,
            channel=self.channel,
            priority=self.priority,
            drift=self.drift,
            amount=self.amount,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_profile_ledger(code: str, label: str) -> DefaultProfileLedger:
    """Starts a default profile ledger in status idle."""
    return DefaultProfileLedger(
        code=code,
        label=label,
        reviewer="",
        starts_at=0,
        channel="",
        priority=0,
        drift=0.0,
        amount=0.0,
        created_at=0,
        status=DefaultProfileLedgerStatus.IDLE,
    )


class DefaultProfileLedgerStore(Protocol):
    """Keeps default profile ledgers by code."""

    def find(self, code: str) -> DefaultProfileLedger | None: ...

    def save(self, item: DefaultProfileLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultProfileLedger]: ...


@dataclass
class MemoryDefaultProfileLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultProfileLedger]
    order: list[str]

    def find(self, code: str) -> DefaultProfileLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultProfileLedger) -> None:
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

    def list(self) -> list[DefaultProfileLedger]:
        out: list[DefaultProfileLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_profile_ledger_store() -> DefaultProfileLedgerStore:
    return MemoryDefaultProfileLedgerStore(items={}, order=[])


@dataclass
class CachedDefaultProfileLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultProfileLedgerStore
    entries: dict[str, DefaultProfileLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultProfileLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultProfileLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultProfileLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultProfileLedger]:
        return self.inner.list()


def new_cached_default_profile_ledger_store(
    inner: MemoryDefaultProfileLedgerStore,
    ttl: int,
    clock: Clock,
) -> DefaultProfileLedgerStore:
    return CachedDefaultProfileLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultProfileLedgerQuery:
    """Selects default profile ledgers. Empty fields match all."""

    channel: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultProfileLedger) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultProfileLedger]) -> list[DefaultProfileLedger]:
        matched: list[DefaultProfileLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_profile_ledgers(
    store: DefaultProfileLedgerStore,
    query: DefaultProfileLedgerQuery,
) -> list[DefaultProfileLedger]:
    return query.apply(store.list())


class DefaultProfileLedgerStep(Protocol):
    """One step of the default profile ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultProfileLedger, value: float) -> float: ...


@dataclass
class MinimumDefaultProfileLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultProfileLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultProfileLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultProfileLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultProfileLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultProfileLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelDefaultProfileLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DefaultProfileLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultProfileLedgerEngine:
    """Runs the default profile ledger steps in order and keeps a trace of each."""

    steps: list[DefaultProfileLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultProfileLedger) -> float:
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

    def evaluate_all(self, items: list[DefaultProfileLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_profile_ledger_engine() -> DefaultProfileLedgerEngine:
    return DefaultProfileLedgerEngine(
        steps=[MinimumDefaultProfileLedgerAdjuster(minimum=11.5), CapDefaultProfileLedgerAdjuster(cap=31831.0), PercentDefaultProfileLedgerAdjuster(percent=-6.3), ChannelDefaultProfileLedgerAdjuster(factors={"retail": 1.39, "online": 1.21, "south": 1.36})],
        trace=[],
        floor=3.5,
        ceiling=19976.0,
    )


@dataclass
class DefaultProfileLedgerView:
    """How screens and exports show a default profile ledger."""

    code: str
    label: str
    reviewer: str
    starts_at: str
    channel: str
    priority: str
    drift_text: str
    amount_text: str
    created_at: str
    status_label: str


def to_default_profile_ledger_view(item: DefaultProfileLedger) -> DefaultProfileLedgerView:
    return DefaultProfileLedgerView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 120),
        reviewer=truncate(item.reviewer, 80),
        starts_at=str(item.starts_at),
        channel=item.channel,
        priority=str(item.priority),
        drift_text=format(item.drift, ".2f"),
        amount_text=format(item.amount, ".2f"),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_profile_ledger_views(items: list[DefaultProfileLedger]) -> list[DefaultProfileLedgerView]:
    views: list[DefaultProfileLedgerView] = []
    for item in items:
        views.append(to_default_profile_ledger_view(item))
    return views


def sum_default_profile_ledger_view(view: DefaultProfileLedgerView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_priority = int(view.priority)
    parsed_drift = float(view.drift_text)
    return float(parsed_starts_at) + float(parsed_priority) + parsed_drift


@dataclass
class DefaultProfileLedgerReport:
    """Totals of default profile ledgers by channel."""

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


def build_default_profile_ledger_report(
    title: str,
    items: list[DefaultProfileLedger],
    clock: Clock,
) -> DefaultProfileLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultProfileLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_default_profile_ledger(score: float) -> str:
    """Names the band a default profile ledger score falls in."""
    if score < 11.9:
        return "elevated"
    if score < 27.1:
        return "critical"
    if score < 48.0:
        return "watch"
    if score < 90.5:
        return "ok"
    return "low"


def default_profile_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_profile_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_default_profile_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
