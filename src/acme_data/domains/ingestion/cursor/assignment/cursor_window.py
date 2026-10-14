"""Cursor windows: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.budget.sync_run_budget import SyncRunBudget
from acme_data.domains.ingestion.sync_run.budget.sync_run_record import sync_run_record_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CursorWindowStatus(StrEnum):
    """Where a cursor window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CursorWindow:
    """The record of a cursor window and its current status."""

    code: str
    name: str
    window_days: int
    watermark: int
    limit: int
    checksum: str
    floor_value: float
    status: CursorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CursorWindowStatus) -> bool:
        match self.status:
            case CursorWindowStatus.PROPOSED:
                return next_ == CursorWindowStatus.REJECTED or next_ == CursorWindowStatus.WITHDRAWN
            case CursorWindowStatus.APPROVED:
                return next_ == CursorWindowStatus.REJECTED
            case CursorWindowStatus.REJECTED:
                return next_ == CursorWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: CursorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cursor window'} {self.code}"

    def net_load(self) -> float:
        return round(self.floor_value * float(self.limit), 2)

    def copy(self) -> CursorWindow:
        return CursorWindow(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            watermark=self.watermark,
            limit=self.limit,
            checksum=self.checksum,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cursor_window(code: str, name: str) -> CursorWindow:
    """Starts a cursor window in status proposed."""
    return CursorWindow(
        code=code,
        name=name,
        window_days=0,
        watermark=0,
        limit=0,
        checksum="",
        floor_value=0.0,
        status=CursorWindowStatus.PROPOSED,
    )


class CursorWindowStore(Protocol):
    """Keeps cursor windows by code."""

    def find(self, code: str) -> CursorWindow | None: ...

    def save(self, item: CursorWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorWindow]: ...


@dataclass
class MemoryCursorWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorWindow]
    order: list[str]

    def find(self, code: str) -> CursorWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorWindow) -> None:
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

    def list(self) -> list[CursorWindow]:
        out: list[CursorWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_window_store() -> CursorWindowStore:
    return MemoryCursorWindowStore(items={}, order=[])


@dataclass
class CachedCursorWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorWindowStore
    entries: dict[str, CursorWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorWindow]:
        return self.inner.list()


def new_cached_cursor_window_store(inner: MemoryCursorWindowStore, ttl: int, clock: Clock) -> CursorWindowStore:
    return CachedCursorWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorWindowQuery:
    """Selects cursor windows. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: CursorWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorWindow]) -> list[CursorWindow]:
        matched: list[CursorWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_windows(store: CursorWindowStore, query: CursorWindowQuery) -> list[CursorWindow]:
    return query.apply(store.list())


class CursorWindowAdjuster(Protocol):
    """One step of the cursor window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorWindow, value: float) -> float: ...


@dataclass
class PercentCursorWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCursorWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CursorWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCursorWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CursorWindowEngine:
    """Runs the cursor window steps in order and keeps a trace of each."""

    steps: list[CursorWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorWindow) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[CursorWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_window_engine() -> CursorWindowEngine:
    return CursorWindowEngine(
        steps=[PercentCursorWindowAdjuster(percent=-16.2), RoundingCursorWindowAdjuster(step=5.0), TieredCursorWindowAdjuster(bounds=[11.0, 363.0, 548.0], rates=[0.87, 1.04, 1.13])],
        trace=[],
        floor=0.6,
        ceiling=34335.7,
    )


@dataclass
class CursorWindowReport:
    """Totals of cursor windows by name."""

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


def build_cursor_window_report(title: str, items: list[CursorWindow], clock: Clock) -> CursorWindowReport:
    groups: dict[str, list[CursorWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return CursorWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def cursor_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_cursor_window_code(code: str) -> str:
    """Puts a cursor window code in its canonical CW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CW-"):
        return clean
    return f"CW-{clean.replace(' ', '-')}"


def summarize_sync_run_budgets_for_window(items: list[SyncRunBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_cursor_windows_from_budget(items: list[SyncRunBudget]) -> list[CursorWindow]:
    out: list[CursorWindow] = []
    for item in items:
        derived = new_cursor_window(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_cursor_window(item: CursorWindow) -> str:
    return sync_run_record_bucket(item.net_load())
