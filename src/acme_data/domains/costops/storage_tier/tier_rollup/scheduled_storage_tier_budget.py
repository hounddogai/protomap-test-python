"""Scheduled storage tier budgets: the record, its stores, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.rule.manual_warehouse_credit_window import (
    ManualWarehouseCreditWindow,
)
from acme_data.domains.costops.warehouse_credit.rule.weighted_warehouse_credit_mapping import (
    weighted_warehouse_credit_mapping_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledStorageTierBudgetStatus(StrEnum):
    """Where a scheduled storage tier budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledStorageTierBudget:
    """One scheduled storage tier budget, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    margin: float
    contact_email: str
    drift: float
    notes: str
    category: str
    status: ScheduledStorageTierBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStorageTierBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStorageTierBudgetStatus) -> bool:
        match self.status:
            case ScheduledStorageTierBudgetStatus.REQUESTED:
                return next_ == ScheduledStorageTierBudgetStatus.EXPIRED
            case ScheduledStorageTierBudgetStatus.GRANTED:
                match next_:
                    case ScheduledStorageTierBudgetStatus.REVOKED | ScheduledStorageTierBudgetStatus.EXPIRED:
                        return True
                return False
            case ScheduledStorageTierBudgetStatus.REVOKED:
                return next_ == ScheduledStorageTierBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledStorageTierBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled storage tier budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled storage tier budget'} {self.code}"

    def net_volume(self) -> float:
        return round(self.drift - self.score, 2)

    def copy(self) -> ScheduledStorageTierBudget:
        return ScheduledStorageTierBudget(
            code=self.code,
            title=self.title,
            score=self.score,
            margin=self.margin,
            contact_email=self.contact_email,
            drift=self.drift,
            notes=self.notes,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_storage_tier_budget(code: str, title: str) -> ScheduledStorageTierBudget:
    """Starts a scheduled storage tier budget in status requested."""
    return ScheduledStorageTierBudget(
        code=code,
        title=title,
        score=0.0,
        margin=0.0,
        contact_email="",
        drift=0.0,
        notes="",
        category="",
        status=ScheduledStorageTierBudgetStatus.REQUESTED,
    )


class ScheduledStorageTierBudgetStore(Protocol):
    """Keeps scheduled storage tier budgets by code."""

    def find(self, code: str) -> ScheduledStorageTierBudget | None: ...

    def save(self, item: ScheduledStorageTierBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledStorageTierBudget]: ...


@dataclass
class MemoryScheduledStorageTierBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledStorageTierBudget]
    order: list[str]

    def find(self, code: str) -> ScheduledStorageTierBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledStorageTierBudget) -> None:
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

    def list(self) -> list[ScheduledStorageTierBudget]:
        out: list[ScheduledStorageTierBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_storage_tier_budget_store() -> ScheduledStorageTierBudgetStore:
    return MemoryScheduledStorageTierBudgetStore(items={}, order=[])


@dataclass
class CachedScheduledStorageTierBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledStorageTierBudgetStore
    entries: dict[str, ScheduledStorageTierBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledStorageTierBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledStorageTierBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledStorageTierBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledStorageTierBudget]:
        return self.inner.list()


def new_cached_scheduled_storage_tier_budget_store(
    inner: MemoryScheduledStorageTierBudgetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledStorageTierBudgetStore:
    return CachedScheduledStorageTierBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledStorageTierBudgetQuery:
    """Selects scheduled storage tier budgets. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledStorageTierBudget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledStorageTierBudget]) -> list[ScheduledStorageTierBudget]:
        matched: list[ScheduledStorageTierBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_storage_tier_budgets(
    store: ScheduledStorageTierBudgetStore,
    query: ScheduledStorageTierBudgetQuery,
) -> list[ScheduledStorageTierBudget]:
    return query.apply(store.list())


class ScheduledStorageTierBudgetAdjuster(Protocol):
    """One step of the scheduled storage tier budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledStorageTierBudget, value: float) -> float: ...


@dataclass
class FlaggedScheduledStorageTierBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledStorageTierBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledStorageTierBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledStorageTierBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledStorageTierBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledStorageTierBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumScheduledStorageTierBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledStorageTierBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledStorageTierBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledStorageTierBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledStorageTierBudgetMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ScheduledStorageTierBudget, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class ScheduledStorageTierBudgetEngine:
    """Runs the scheduled storage tier budget steps in order and keeps a trace of each."""

    steps: list[ScheduledStorageTierBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledStorageTierBudget) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledStorageTierBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_storage_tier_budget_engine(flags: Registry) -> ScheduledStorageTierBudgetEngine:
    return ScheduledStorageTierBudgetEngine(
        steps=[FlaggedScheduledStorageTierBudgetAdjuster(flags=flags, flag="scheduled-storage-tier-budget-seasonal", percent=-7.4), RoundingScheduledStorageTierBudgetAdjuster(step=0.05), TieredScheduledStorageTierBudgetAdjuster(bounds=[4193.0, 6840.0], rates=[1.05, 1.07]), MinimumScheduledStorageTierBudgetAdjuster(minimum=41.9), CapScheduledStorageTierBudgetAdjuster(cap=30935.0), ScheduledStorageTierBudgetMarginOffsetAdjuster(weight=1.41)],
        trace=[],
        floor=0.8,
        ceiling=32074.5,
    )


@dataclass
class ScheduledStorageTierBudgetReport:
    """Totals of scheduled storage tier budgets by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_scheduled_storage_tier_budget_report(
    title: str,
    items: list[ScheduledStorageTierBudget],
    clock: Clock,
) -> ScheduledStorageTierBudgetReport:
    groups: dict[str, list[ScheduledStorageTierBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledStorageTierBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return ScheduledStorageTierBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_storage_tier_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_storage_tier_budget(score: float) -> str:
    """Names the band a scheduled storage tier budget score falls in."""
    if score < 4.4:
        return "medium"
    if score < 79.3:
        return "ok"
    return "minimal"


def scheduled_storage_tier_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_manual_warehouse_credit_windows_for_budget(
    items: list[ManualWarehouseCreditWindow],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_storage_tier_budgets_from_window(
    items: list[ManualWarehouseCreditWindow],
) -> list[ScheduledStorageTierBudget]:
    out: list[ScheduledStorageTierBudget] = []
    for item in items:
        derived = new_scheduled_storage_tier_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_scheduled_storage_tier_budget(item: ScheduledStorageTierBudget) -> str:
    return weighted_warehouse_credit_mapping_bucket(item.net_volume())
