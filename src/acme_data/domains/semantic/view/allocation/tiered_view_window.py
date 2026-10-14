"""Tiered view windows: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_batch.default_cache_entry_quota import (
    normalize_default_cache_entry_quota_code,
)
from acme_data.domains.semantic.cache_entry.entry_batch.regional_cache_entry_policy import RegionalCacheEntryPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredViewWindowStatus(StrEnum):
    """Where a tiered view window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredViewWindow:
    """A tiered view window. Its code is unique within a tenant."""

    code: str
    name: str
    unit: str
    locale: str
    notes: str
    approved: bool
    updated_at: int
    maximum: float
    duration_minutes: int
    status: TieredViewWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredViewWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredViewWindowStatus) -> bool:
        match self.status:
            case TieredViewWindowStatus.DRAFT:
                match next_:
                    case TieredViewWindowStatus.PENDING:
                        return True
                return False
            case TieredViewWindowStatus.PENDING:
                match next_:
                    case TieredViewWindowStatus.ACTIVE:
                        return True
                return False
            case TieredViewWindowStatus.ACTIVE:
                return next_ == TieredViewWindowStatus.SUSPENDED
            case TieredViewWindowStatus.SUSPENDED:
                return next_ == TieredViewWindowStatus.CLOSED
        return False

    def move_to(self, next_: TieredViewWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered view window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered view window'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.updated_at) + float(self.duration_minutes), 2)

    def copy(self) -> TieredViewWindow:
        return TieredViewWindow(
            code=self.code,
            name=self.name,
            unit=self.unit,
            locale=self.locale,
            notes=self.notes,
            approved=self.approved,
            updated_at=self.updated_at,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_view_window(code: str, name: str) -> TieredViewWindow:
    """Starts a tiered view window in status draft."""
    return TieredViewWindow(
        code=code,
        name=name,
        unit="",
        locale="",
        notes="",
        approved=False,
        updated_at=0,
        maximum=0.0,
        duration_minutes=0,
        status=TieredViewWindowStatus.DRAFT,
    )


class TieredViewWindowRule(Protocol):
    """A rule a tiered view window must pass. Check returns its problems, or none."""

    def check(self, item: TieredViewWindow) -> list[str]: ...


@dataclass
class TieredViewWindowRequiredLocaleRule:
    message: str

    def check(self, item: TieredViewWindow) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredViewWindowCodeLengthRule:
    max_length: int

    def check(self, item: TieredViewWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewWindowUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredViewWindow) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class TieredViewWindowRequiredNameRule:
    message: str

    def check(self, item: TieredViewWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredViewWindowDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: TieredViewWindow) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredViewWindowNameLengthRule:
    max_length: int

    def check(self, item: TieredViewWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewWindowValidator:
    """Runs every rule of a tiered view window."""

    rules: list[TieredViewWindowRule]

    def validate(self, item: TieredViewWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredViewWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredViewWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_view_window_validator() -> TieredViewWindowValidator:
    return TieredViewWindowValidator(
        rules=[TieredViewWindowRequiredLocaleRule(message="tiered view window needs a value"), TieredViewWindowCodeLengthRule(max_length=120), TieredViewWindowUpdatedAtRangeRule(min=32, max=32), TieredViewWindowRequiredNameRule(message="tiered view window needs an entry"), TieredViewWindowDurationMinutesRangeRule(min=3600, max=86400), TieredViewWindowNameLengthRule(max_length=120)],
    )


class TieredViewWindowStore(Protocol):
    """Keeps tiered view windows by code."""

    def find(self, code: str) -> TieredViewWindow | None: ...

    def save(self, item: TieredViewWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredViewWindow]: ...


@dataclass
class MemoryTieredViewWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredViewWindow]
    order: list[str]

    def find(self, code: str) -> TieredViewWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredViewWindow) -> None:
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

    def list(self) -> list[TieredViewWindow]:
        out: list[TieredViewWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_view_window_store() -> TieredViewWindowStore:
    return MemoryTieredViewWindowStore(items={}, order=[])


@dataclass
class CachedTieredViewWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredViewWindowStore
    entries: dict[str, TieredViewWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredViewWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredViewWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredViewWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredViewWindow]:
        return self.inner.list()


def new_cached_tiered_view_window_store(
    inner: MemoryTieredViewWindowStore,
    ttl: int,
    clock: Clock,
) -> TieredViewWindowStore:
    return CachedTieredViewWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredViewWindowQuery:
    """Selects tiered view windows. Empty fields match all."""

    unit: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredViewWindow) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredViewWindow]) -> list[TieredViewWindow]:
        matched: list[TieredViewWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_view_windows(store: TieredViewWindowStore, query: TieredViewWindowQuery) -> list[TieredViewWindow]:
    return query.apply(store.list())


class TieredViewWindowAdjuster(Protocol):
    """One step of the tiered view window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredViewWindow, value: float) -> float: ...


@dataclass
class RoundingTieredViewWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredViewWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class UnitTieredViewWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: TieredViewWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredViewWindowUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: TieredViewWindow, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredViewWindowEngine:
    """Runs the tiered view window steps in order and keeps a trace of each."""

    steps: list[TieredViewWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredViewWindow) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredViewWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_view_window_engine() -> TieredViewWindowEngine:
    return TieredViewWindowEngine(
        steps=[RoundingTieredViewWindowAdjuster(step=0.25), UnitTieredViewWindowAdjuster(factors={"retail": 1.03, "east": 0.79, "online": 1.4}), TieredViewWindowUpdatedAtOffsetAdjuster(weight=1.27)],
        trace=[],
        floor=4.6,
        ceiling=35106.9,
    )


@dataclass
class TieredViewWindowReport:
    """Totals of tiered view windows by unit."""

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


def build_tiered_view_window_report(
    title: str,
    items: list[TieredViewWindow],
    clock: Clock,
) -> TieredViewWindowReport:
    groups: dict[str, list[TieredViewWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredViewWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return TieredViewWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredViewWindowCoordinator:
    """Moves tiered view windows through their life cycle and keeps a journal of what it did."""

    store: TieredViewWindowStore
    validator: TieredViewWindowValidator
    clock: Clock
    journal: list[str]
    engine: TieredViewWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view window {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredViewWindowStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredViewWindowStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view window {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_view_window_coordinator(store: TieredViewWindowStore, clock: Clock) -> TieredViewWindowCoordinator:
    return TieredViewWindowCoordinator(
        store=store,
        validator=default_tiered_view_window_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_view_window_engine(),
    )


def merge_tiered_view_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_view_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_tiered_view_window(score: float) -> str:
    """Names the band a tiered view window score falls in."""
    if score < 2.0:
        return "high"
    if score < 54.1:
        return "ok"
    if score < 81.5:
        return "medium"
    if score < 88.2:
        return "low"
    return "elevated"


def summarize_regional_cache_entry_policies_for_window(items: list[RegionalCacheEntryPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_tiered_view_windows_from_policy(items: list[RegionalCacheEntryPolicy]) -> list[TieredViewWindow]:
    out: list[TieredViewWindow] = []
    for item in items:
        derived = new_tiered_view_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_tiered_view_window(item: TieredViewWindow) -> str:
    return normalize_default_cache_entry_quota_code(item.code)
