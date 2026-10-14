"""Storage tier budgets: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierBudgetStatus(StrEnum):
    """Where a storage tier budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StorageTierBudget:
    """A storage tier budget as the storage tier team keeps it."""

    code: str
    name: str
    limit: int
    ratio: float
    rate: float
    column: str
    ends_at: int
    created_at: int
    label: str
    unit: str
    status: StorageTierBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StorageTierBudgetStatus) -> bool:
        match self.status:
            case StorageTierBudgetStatus.OPEN:
                return next_ == StorageTierBudgetStatus.IN_REVIEW or next_ == StorageTierBudgetStatus.ARCHIVED
            case StorageTierBudgetStatus.IN_REVIEW:
                match next_:
                    case StorageTierBudgetStatus.RESOLVED | StorageTierBudgetStatus.REOPENED:
                        return True
                return False
            case StorageTierBudgetStatus.RESOLVED:
                match next_:
                    case StorageTierBudgetStatus.ARCHIVED:
                        return True
                return False
            case StorageTierBudgetStatus.REOPENED:
                return next_ == StorageTierBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: StorageTierBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'storage tier budget'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.created_at) * self.ratio, 2)

    def copy(self) -> StorageTierBudget:
        return StorageTierBudget(
            code=self.code,
            name=self.name,
            limit=self.limit,
            ratio=self.ratio,
            rate=self.rate,
            column=self.column,
            ends_at=self.ends_at,
            created_at=self.created_at,
            label=self.label,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_storage_tier_budget(code: str, name: str) -> StorageTierBudget:
    """Starts a storage tier budget in status open."""
    return StorageTierBudget(
        code=code,
        name=name,
        limit=0,
        ratio=0.0,
        rate=0.0,
        column="",
        ends_at=0,
        created_at=0,
        label="",
        unit="",
        status=StorageTierBudgetStatus.OPEN,
    )


class StorageTierBudgetStore(Protocol):
    """Keeps storage tier budgets by code."""

    def find(self, code: str) -> StorageTierBudget | None: ...

    def save(self, item: StorageTierBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierBudget]: ...


@dataclass
class MemoryStorageTierBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierBudget]
    order: list[str]

    def find(self, code: str) -> StorageTierBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierBudget) -> None:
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

    def list(self) -> list[StorageTierBudget]:
        out: list[StorageTierBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_budget_store() -> StorageTierBudgetStore:
    return MemoryStorageTierBudgetStore(items={}, order=[])


@dataclass
class CachedStorageTierBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierBudgetStore
    entries: dict[str, StorageTierBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierBudget]:
        return self.inner.list()


def new_cached_storage_tier_budget_store(
    inner: MemoryStorageTierBudgetStore,
    ttl: int,
    clock: Clock,
) -> StorageTierBudgetStore:
    return CachedStorageTierBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierBudgetQuery:
    """Selects storage tier budgets. Empty fields match all."""

    unit: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierBudget) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierBudget]) -> list[StorageTierBudget]:
        matched: list[StorageTierBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_budgets(
    store: StorageTierBudgetStore,
    query: StorageTierBudgetQuery,
) -> list[StorageTierBudget]:
    return query.apply(store.list())


class StorageTierBudgetStep(Protocol):
    """One step of the storage tier budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierBudget, value: float) -> float: ...


@dataclass
class TieredStorageTierBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitStorageTierBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: StorageTierBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingStorageTierBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStorageTierBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStorageTierBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StorageTierBudgetEngine:
    """Runs the storage tier budget steps in order and keeps a trace of each."""

    steps: list[StorageTierBudgetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StorageTierBudget) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[StorageTierBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_storage_tier_budget_engine() -> StorageTierBudgetEngine:
    return StorageTierBudgetEngine(
        steps=[TieredStorageTierBudgetAdjuster(bounds=[590.0, 4482.0, 6708.0], rates=[0.94, 1.01, 0.91]), UnitStorageTierBudgetAdjuster(factors={"central": 0.94, "retail": 1.39, "south": 1.05}), RoundingStorageTierBudgetAdjuster(step=1.0), PercentStorageTierBudgetAdjuster(percent=-7.0), CapStorageTierBudgetAdjuster(cap=19795.0)],
        trace=[],
        floor=0.9,
        ceiling=65330.3,
    )


@dataclass
class StorageTierBudgetView:
    """How screens and exports show a storage tier budget."""

    code: str
    name: str
    limit: str
    ratio_text: str
    rate: str
    column: str
    ends_at: str
    created_at: str
    label: str
    unit: str
    status_label: str


def to_storage_tier_budget_view(item: StorageTierBudget) -> StorageTierBudgetView:
    return StorageTierBudgetView(
        code=item.code,
        name=item.name,
        limit=str(item.limit),
        ratio_text=format(item.ratio, ".2f"),
        rate=format(item.rate, ".2f"),
        column=item.column,
        ends_at=str(item.ends_at),
        created_at=str(item.created_at),
        label=truncate(item.label, 120),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_budget_views(items: list[StorageTierBudget]) -> list[StorageTierBudgetView]:
    views: list[StorageTierBudgetView] = []
    for item in items:
        views.append(to_storage_tier_budget_view(item))
    return views


def sum_storage_tier_budget_view(view: StorageTierBudgetView) -> float:
    parsed_limit = int(view.limit)
    parsed_ratio = float(view.ratio_text)
    parsed_rate = float(view.rate)
    return float(parsed_limit) + parsed_ratio + parsed_rate


@dataclass
class StorageTierBudgetReport:
    """Totals of storage tier budgets by unit."""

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


def build_storage_tier_budget_report(
    title: str,
    items: list[StorageTierBudget],
    clock: Clock,
) -> StorageTierBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def storage_tier_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_storage_tier_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_storage_tier_budget(score: float) -> str:
    """Names the band a storage tier budget score falls in."""
    if score < 6.2:
        return "minimal"
    if score < 68.9:
        return "watch"
    if score < 97.6:
        return "low"
    return "critical"


def merge_storage_tier_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
