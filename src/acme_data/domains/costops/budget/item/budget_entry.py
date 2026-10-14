"""Budget entries: the record, its stores, calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.assignment.budget_assignment import normalize_budget_assignment_code
from acme_data.domains.costops.budget.assignment.regional_budget_quota import RegionalBudgetQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BudgetEntryStatus(StrEnum):
    """Where a budget entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BudgetEntry:
    """One budget entry, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    expires_at: int
    watermark: int
    country: str
    summary: str
    tags: list[str]
    status: BudgetEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BudgetEntryStatus) -> bool:
        match self.status:
            case BudgetEntryStatus.IDLE:
                return next_ == BudgetEntryStatus.WARMING or next_ == BudgetEntryStatus.READY
            case BudgetEntryStatus.WARMING:
                match next_:
                    case BudgetEntryStatus.READY | BudgetEntryStatus.STOPPED:
                        return True
                return False
            case BudgetEntryStatus.READY:
                match next_:
                    case BudgetEntryStatus.DRAINING:
                        return True
                return False
            case BudgetEntryStatus.DRAINING:
                return next_ == BudgetEntryStatus.STOPPED
        return False

    def move_to(self, next_: BudgetEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'budget entry'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(float(self.expires_at) + float(self.watermark), 2)

    def copy(self) -> BudgetEntry:
        return BudgetEntry(
            code=self.code,
            title=self.title,
            description=self.description,
            expires_at=self.expires_at,
            watermark=self.watermark,
            country=self.country,
            summary=self.summary,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_budget_entry(code: str, title: str) -> BudgetEntry:
    """Starts a budget entry in status idle."""
    return BudgetEntry(
        code=code,
        title=title,
        description="",
        expires_at=0,
        watermark=0,
        country="",
        summary="",
        tags=[],
        status=BudgetEntryStatus.IDLE,
    )


class BudgetEntryStore(Protocol):
    """Keeps budget entries by code."""

    def find(self, code: str) -> BudgetEntry | None: ...

    def save(self, item: BudgetEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetEntry]: ...


@dataclass
class MemoryBudgetEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetEntry]
    order: list[str]

    def find(self, code: str) -> BudgetEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetEntry) -> None:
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

    def list(self) -> list[BudgetEntry]:
        out: list[BudgetEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_entry_store() -> BudgetEntryStore:
    return MemoryBudgetEntryStore(items={}, order=[])


@dataclass
class CachedBudgetEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetEntryStore
    entries: dict[str, BudgetEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetEntry]:
        return self.inner.list()


def new_cached_budget_entry_store(inner: MemoryBudgetEntryStore, ttl: int, clock: Clock) -> BudgetEntryStore:
    return CachedBudgetEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetEntryQuery:
    """Selects budget entries. Empty fields match all."""

    country: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetEntry) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetEntry]) -> list[BudgetEntry]:
        matched: list[BudgetEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_entries(store: BudgetEntryStore, query: BudgetEntryQuery) -> list[BudgetEntry]:
    return query.apply(store.list())


class BudgetEntryStep(Protocol):
    """One step of the budget entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetEntry, value: float) -> float: ...


@dataclass
class CountryBudgetEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: BudgetEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBudgetEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBudgetEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBudgetEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BudgetEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumBudgetEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BudgetEntryEngine:
    """Runs the budget entry steps in order and keeps a trace of each."""

    steps: list[BudgetEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetEntry) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_entry_engine(flags: Registry) -> BudgetEntryEngine:
    return BudgetEntryEngine(
        steps=[CountryBudgetEntryAdjuster(factors={"central": 0.91}), PercentBudgetEntryAdjuster(percent=22.9), FlaggedBudgetEntryAdjuster(flags=flags, flag="budget-entry-legacy", percent=2.4), RoundingBudgetEntryAdjuster(step=0.05), MinimumBudgetEntryAdjuster(minimum=2.3)],
        trace=[],
        floor=0.4,
        ceiling=52779.2,
    )


@dataclass
class BudgetEntryView:
    """How screens and exports show a budget entry."""

    code: str
    title: str
    description: str
    expires_at: str
    watermark_text: str
    country: str
    summary: str
    status_label: str


def to_budget_entry_view(item: BudgetEntry) -> BudgetEntryView:
    return BudgetEntryView(
        code=truncate(item.code, 64),
        title=item.title,
        description=item.description,
        expires_at=str(item.expires_at),
        watermark_text=str(item.watermark),
        country=item.country,
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_budget_entry_views(items: list[BudgetEntry]) -> list[BudgetEntryView]:
    views: list[BudgetEntryView] = []
    for item in items:
        views.append(to_budget_entry_view(item))
    return views


def sum_budget_entry_view(view: BudgetEntryView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_expires_at) + float(parsed_watermark)


def budget_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_budget_entry(score: float) -> str:
    """Names the band a budget entry score falls in."""
    if score < 1.7:
        return "medium"
    if score < 85.6:
        return "elevated"
    return "ok"


def budget_entry_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_regional_budget_quotas_for_entry(items: list[RegionalBudgetQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_budget_entries_from_quota(items: list[RegionalBudgetQuota]) -> list[BudgetEntry]:
    out: list[BudgetEntry] = []
    for item in items:
        derived = new_budget_entry(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_budget_entry(item: BudgetEntry) -> str:
    return normalize_budget_assignment_code(item.code)
