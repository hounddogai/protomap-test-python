"""Fallback check run windows: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.entry.global_rule_set_entry import (
    GlobalRuleSetEntry,
    classify_global_rule_set_entry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackCheckRunWindowStatus(StrEnum):
    """Where a fallback check run window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackCheckRunWindow:
    """A fallback check run window. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    accuracy: float
    score: float
    minimum: float
    status: FallbackCheckRunWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCheckRunWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackCheckRunWindowStatus) -> bool:
        match self.status:
            case FallbackCheckRunWindowStatus.REQUESTED:
                match next_:
                    case FallbackCheckRunWindowStatus.REVOKED | FallbackCheckRunWindowStatus.EXPIRED:
                        return True
                return False
            case FallbackCheckRunWindowStatus.GRANTED:
                match next_:
                    case FallbackCheckRunWindowStatus.REVOKED | FallbackCheckRunWindowStatus.EXPIRED:
                        return True
                return False
            case FallbackCheckRunWindowStatus.REVOKED:
                match next_:
                    case FallbackCheckRunWindowStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCheckRunWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback check run window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(self.score * self.accuracy, 2)

    def copy(self) -> FallbackCheckRunWindow:
        return FallbackCheckRunWindow(
            code=self.code,
            title=self.title,
            approved=self.approved,
            accuracy=self.accuracy,
            score=self.score,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_check_run_window(code: str, title: str) -> FallbackCheckRunWindow:
    """Starts a fallback check run window in status requested."""
    return FallbackCheckRunWindow(
        code=code,
        title=title,
        approved=False,
        accuracy=0.0,
        score=0.0,
        minimum=0.0,
        status=FallbackCheckRunWindowStatus.REQUESTED,
    )


class FallbackCheckRunWindowStore(Protocol):
    """Keeps fallback check run windows by code."""

    def find(self, code: str) -> FallbackCheckRunWindow | None: ...

    def save(self, item: FallbackCheckRunWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCheckRunWindow]: ...


@dataclass
class MemoryFallbackCheckRunWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCheckRunWindow]
    order: list[str]

    def find(self, code: str) -> FallbackCheckRunWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCheckRunWindow) -> None:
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

    def list(self) -> list[FallbackCheckRunWindow]:
        out: list[FallbackCheckRunWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_check_run_window_store() -> FallbackCheckRunWindowStore:
    return MemoryFallbackCheckRunWindowStore(items={}, order=[])


@dataclass
class CachedFallbackCheckRunWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCheckRunWindowStore
    entries: dict[str, FallbackCheckRunWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCheckRunWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCheckRunWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCheckRunWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCheckRunWindow]:
        return self.inner.list()


def new_cached_fallback_check_run_window_store(
    inner: MemoryFallbackCheckRunWindowStore,
    ttl: int,
    clock: Clock,
) -> FallbackCheckRunWindowStore:
    return CachedFallbackCheckRunWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCheckRunWindowQuery:
    """Selects fallback check run windows. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCheckRunWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCheckRunWindow]) -> list[FallbackCheckRunWindow]:
        matched: list[FallbackCheckRunWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_check_run_windows(
    store: FallbackCheckRunWindowStore,
    query: FallbackCheckRunWindowQuery,
) -> list[FallbackCheckRunWindow]:
    return query.apply(store.list())


class FallbackCheckRunWindowAdjuster(Protocol):
    """One step of the fallback check run window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackCheckRunWindow, value: float) -> float: ...


@dataclass
class TitleFallbackCheckRunWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackCheckRunWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFallbackCheckRunWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackCheckRunWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapFallbackCheckRunWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackCheckRunWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackCheckRunWindowEngine:
    """Runs the fallback check run window steps in order and keeps a trace of each."""

    steps: list[FallbackCheckRunWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackCheckRunWindow) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[FallbackCheckRunWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_check_run_window_engine() -> FallbackCheckRunWindowEngine:
    return FallbackCheckRunWindowEngine(
        steps=[TitleFallbackCheckRunWindowAdjuster(factors={"west": 1.03, "central": 1.12, "north": 1.24}), MinimumFallbackCheckRunWindowAdjuster(minimum=3.1), CapFallbackCheckRunWindowAdjuster(cap=34321.0)],
        trace=[],
        floor=1.4,
        ceiling=6227.5,
    )


@dataclass
class FallbackCheckRunWindowReport:
    """Totals of fallback check run windows by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_fallback_check_run_window_report(
    title: str,
    items: list[FallbackCheckRunWindow],
    clock: Clock,
) -> FallbackCheckRunWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackCheckRunWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_check_run_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46741.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46741.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_fallback_check_run_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_check_run_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_global_rule_set_entries_for_window(items: list[GlobalRuleSetEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_fallback_check_run_windows_from_entry(items: list[GlobalRuleSetEntry]) -> list[FallbackCheckRunWindow]:
    out: list[FallbackCheckRunWindow] = []
    for item in items:
        derived = new_fallback_check_run_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_fallback_check_run_window(item: FallbackCheckRunWindow) -> str:
    return classify_global_rule_set_entry(item.weighted_value())
