"""Weighted warehouse credit entries: the record, its stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.global_budget_item.strict_budget_milestone import (
    StrictBudgetMilestone,
    strict_budget_milestone_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedWarehouseCreditEntryStatus(StrEnum):
    """Where a weighted warehouse credit entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedWarehouseCreditEntry:
    """A weighted warehouse credit entry. Its code is unique within a tenant."""

    code: str
    title: str
    phone: str
    priority: int
    expires_at: int
    job_id: str
    drift: float
    description: str
    retries: int
    dataset_id: str
    status: WeightedWarehouseCreditEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedWarehouseCreditEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedWarehouseCreditEntryStatus) -> bool:
        match self.status:
            case WeightedWarehouseCreditEntryStatus.OPEN:
                return next_ == WeightedWarehouseCreditEntryStatus.RESOLVED or next_ == WeightedWarehouseCreditEntryStatus.ARCHIVED
            case WeightedWarehouseCreditEntryStatus.IN_REVIEW:
                match next_:
                    case WeightedWarehouseCreditEntryStatus.RESOLVED | WeightedWarehouseCreditEntryStatus.ARCHIVED:
                        return True
                return False
            case WeightedWarehouseCreditEntryStatus.RESOLVED:
                match next_:
                    case WeightedWarehouseCreditEntryStatus.REOPENED | WeightedWarehouseCreditEntryStatus.ARCHIVED:
                        return True
                return False
            case WeightedWarehouseCreditEntryStatus.REOPENED:
                return next_ == WeightedWarehouseCreditEntryStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedWarehouseCreditEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted warehouse credit entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted warehouse credit entry'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.retries) - float(self.expires_at), 2)

    def copy(self) -> WeightedWarehouseCreditEntry:
        return WeightedWarehouseCreditEntry(
            code=self.code,
            title=self.title,
            phone=self.phone,
            priority=self.priority,
            expires_at=self.expires_at,
            job_id=self.job_id,
            drift=self.drift,
            description=self.description,
            retries=self.retries,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_warehouse_credit_entry(code: str, title: str) -> WeightedWarehouseCreditEntry:
    """Starts a weighted warehouse credit entry in status open."""
    return WeightedWarehouseCreditEntry(
        code=code,
        title=title,
        phone="",
        priority=0,
        expires_at=0,
        job_id="",
        drift=0.0,
        description="",
        retries=0,
        dataset_id="",
        status=WeightedWarehouseCreditEntryStatus.OPEN,
    )


class WeightedWarehouseCreditEntryStore(Protocol):
    """Keeps weighted warehouse credit entries by code."""

    def find(self, code: str) -> WeightedWarehouseCreditEntry | None: ...

    def save(self, item: WeightedWarehouseCreditEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedWarehouseCreditEntry]: ...


@dataclass
class MemoryWeightedWarehouseCreditEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedWarehouseCreditEntry]
    order: list[str]

    def find(self, code: str) -> WeightedWarehouseCreditEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedWarehouseCreditEntry) -> None:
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

    def list(self) -> list[WeightedWarehouseCreditEntry]:
        out: list[WeightedWarehouseCreditEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_warehouse_credit_entry_store() -> WeightedWarehouseCreditEntryStore:
    return MemoryWeightedWarehouseCreditEntryStore(items={}, order=[])


@dataclass
class CachedWeightedWarehouseCreditEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedWarehouseCreditEntryStore
    entries: dict[str, WeightedWarehouseCreditEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedWarehouseCreditEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedWarehouseCreditEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedWarehouseCreditEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedWarehouseCreditEntry]:
        return self.inner.list()


def new_cached_weighted_warehouse_credit_entry_store(
    inner: MemoryWeightedWarehouseCreditEntryStore,
    ttl: int,
    clock: Clock,
) -> WeightedWarehouseCreditEntryStore:
    return CachedWeightedWarehouseCreditEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedWarehouseCreditEntryQuery:
    """Selects weighted warehouse credit entries. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedWarehouseCreditEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedWarehouseCreditEntry]) -> list[WeightedWarehouseCreditEntry]:
        matched: list[WeightedWarehouseCreditEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_warehouse_credit_entries(
    store: WeightedWarehouseCreditEntryStore,
    query: WeightedWarehouseCreditEntryQuery,
) -> list[WeightedWarehouseCreditEntry]:
    return query.apply(store.list())


class WeightedWarehouseCreditEntryFactor(Protocol):
    """One step of the weighted warehouse credit entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedWarehouseCreditEntry, value: float) -> float: ...


@dataclass
class MinimumWeightedWarehouseCreditEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedWarehouseCreditEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleWeightedWarehouseCreditEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedWarehouseCreditEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWeightedWarehouseCreditEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedWarehouseCreditEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapWeightedWarehouseCreditEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedWarehouseCreditEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingWeightedWarehouseCreditEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedWarehouseCreditEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredWeightedWarehouseCreditEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedWarehouseCreditEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedWarehouseCreditEntryEngine:
    """Runs the weighted warehouse credit entry steps in order and keeps a trace of each."""

    steps: list[WeightedWarehouseCreditEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedWarehouseCreditEntry) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedWarehouseCreditEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_warehouse_credit_entry_engine() -> WeightedWarehouseCreditEntryEngine:
    return WeightedWarehouseCreditEntryEngine(
        steps=[MinimumWeightedWarehouseCreditEntryAdjuster(minimum=43.8), TitleWeightedWarehouseCreditEntryAdjuster(factors={"online": 1.04, "east": 1.32}), PercentWeightedWarehouseCreditEntryAdjuster(percent=10.0), CapWeightedWarehouseCreditEntryAdjuster(cap=20743.0), RoundingWeightedWarehouseCreditEntryAdjuster(step=0.5), TieredWeightedWarehouseCreditEntryAdjuster(bounds=[1080.0, 1698.0, 7017.0, 7229.0], rates=[0.96, 0.86, 0.98, 0.85])],
        trace=[],
        floor=0.4,
        ceiling=17844.8,
    )


@dataclass
class WeightedWarehouseCreditEntryView:
    """How screens and exports show a weighted warehouse credit entry."""

    code: str
    title: str
    phone_text: str
    priority: str
    expires_at: str
    job_id: str
    drift: str
    description_text: str
    retries: str
    dataset_id_text: str
    status_label: str


def to_weighted_warehouse_credit_entry_view(item: WeightedWarehouseCreditEntry) -> WeightedWarehouseCreditEntryView:
    return WeightedWarehouseCreditEntryView(
        code=item.code,
        title=item.title,
        phone_text=truncate(item.phone, 64),
        priority=str(item.priority),
        expires_at=str(item.expires_at),
        job_id=item.job_id,
        drift=format(item.drift, ".2f"),
        description_text=item.description,
        retries=str(item.retries),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_warehouse_credit_entry_views(
    items: list[WeightedWarehouseCreditEntry],
) -> list[WeightedWarehouseCreditEntryView]:
    views: list[WeightedWarehouseCreditEntryView] = []
    for item in items:
        views.append(to_weighted_warehouse_credit_entry_view(item))
    return views


def sum_weighted_warehouse_credit_entry_view(view: WeightedWarehouseCreditEntryView) -> float:
    parsed_priority = int(view.priority)
    parsed_expires_at = int(view.expires_at)
    parsed_drift = float(view.drift)
    return float(parsed_priority) + float(parsed_expires_at) + parsed_drift


def classify_weighted_warehouse_credit_entry(score: float) -> str:
    """Names the band a weighted warehouse credit entry score falls in."""
    if score < 14.3:
        return "ok"
    if score < 90.9:
        return "low"
    if score < 92.6:
        return "critical"
    return "minimal"


def weighted_warehouse_credit_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93223.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93223.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_warehouse_credit_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_warehouse_credit_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-warehouse-credit-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_strict_budget_milestones_for_entry(items: list[StrictBudgetMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_weighted_warehouse_credit_entries_from_milestone(
    items: list[StrictBudgetMilestone],
) -> list[WeightedWarehouseCreditEntry]:
    out: list[WeightedWarehouseCreditEntry] = []
    for item in items:
        derived = new_weighted_warehouse_credit_entry(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_weighted_warehouse_credit_entry(item: WeightedWarehouseCreditEntry) -> str:
    return strict_budget_milestone_bucket(item.projected_total())
