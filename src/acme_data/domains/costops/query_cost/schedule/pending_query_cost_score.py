"""Pending query cost scores: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.estimate.query_cost_metric import (
    QueryCostMetric,
    query_cost_metric_bucket,
)
from acme_data.domains.costops.storage_tier.entry.fallback_storage_tier_ledger import FallbackStorageTierLedger
from acme_data.domains.costops.storage_tier.entry.seasonal_storage_tier_slot import (
    classify_seasonal_storage_tier_slot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingQueryCostScoreStatus(StrEnum):
    """Where a pending query cost score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingQueryCostScore:
    """A pending query cost score as the query cost team keeps it."""

    code: str
    name: str
    dataset_id: str
    null_ratio: float
    label: str
    description: str
    rate: float
    title: str
    schema_version: int
    accuracy: float
    drift: float
    status: PendingQueryCostScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryCostScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryCostScoreStatus) -> bool:
        match self.status:
            case PendingQueryCostScoreStatus.PLANNED:
                return next_ == PendingQueryCostScoreStatus.IN_PROGRESS or next_ == PendingQueryCostScoreStatus.CANCELLED
            case PendingQueryCostScoreStatus.SCHEDULED:
                match next_:
                    case PendingQueryCostScoreStatus.COMPLETED:
                        return True
                return False
            case PendingQueryCostScoreStatus.IN_PROGRESS:
                match next_:
                    case PendingQueryCostScoreStatus.COMPLETED:
                        return True
                return False
            case PendingQueryCostScoreStatus.COMPLETED:
                match next_:
                    case PendingQueryCostScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingQueryCostScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query cost score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'pending query cost score'} {self.code}"

    def effective_load(self) -> float:
        return round(self.accuracy * self.rate, 2)

    def copy(self) -> PendingQueryCostScore:
        return PendingQueryCostScore(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            null_ratio=self.null_ratio,
            label=self.label,
            description=self.description,
            rate=self.rate,
            title=self.title,
            schema_version=self.schema_version,
            accuracy=self.accuracy,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_query_cost_score(code: str, name: str) -> PendingQueryCostScore:
    """Starts a pending query cost score in status planned."""
    return PendingQueryCostScore(
        code=code,
        name=name,
        dataset_id="",
        null_ratio=0.0,
        label="",
        description="",
        rate=0.0,
        title="",
        schema_version=0,
        accuracy=0.0,
        drift=0.0,
        status=PendingQueryCostScoreStatus.PLANNED,
    )


class PendingQueryCostScoreStore(Protocol):
    """Keeps pending query cost scores by code."""

    def find(self, code: str) -> PendingQueryCostScore | None: ...

    def save(self, item: PendingQueryCostScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryCostScore]: ...


@dataclass
class MemoryPendingQueryCostScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryCostScore]
    order: list[str]

    def find(self, code: str) -> PendingQueryCostScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryCostScore) -> None:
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

    def list(self) -> list[PendingQueryCostScore]:
        out: list[PendingQueryCostScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_cost_score_store() -> PendingQueryCostScoreStore:
    return MemoryPendingQueryCostScoreStore(items={}, order=[])


@dataclass
class CachedPendingQueryCostScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryCostScoreStore
    entries: dict[str, PendingQueryCostScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryCostScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryCostScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryCostScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryCostScore]:
        return self.inner.list()


def new_cached_pending_query_cost_score_store(
    inner: MemoryPendingQueryCostScoreStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryCostScoreStore:
    return CachedPendingQueryCostScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryCostScoreQuery:
    """Selects pending query cost scores. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryCostScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryCostScore]) -> list[PendingQueryCostScore]:
        matched: list[PendingQueryCostScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_cost_scores(
    store: PendingQueryCostScoreStore,
    query: PendingQueryCostScoreQuery,
) -> list[PendingQueryCostScore]:
    return query.apply(store.list())


class PendingQueryCostScoreFactor(Protocol):
    """One step of the pending query cost score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingQueryCostScore, value: float) -> float: ...


@dataclass
class RoundingPendingQueryCostScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingQueryCostScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPendingQueryCostScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingQueryCostScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NamePendingQueryCostScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PendingQueryCostScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPendingQueryCostScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingQueryCostScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingQueryCostScoreEngine:
    """Runs the pending query cost score steps in order and keeps a trace of each."""

    steps: list[PendingQueryCostScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingQueryCostScore) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingQueryCostScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_query_cost_score_engine() -> PendingQueryCostScoreEngine:
    return PendingQueryCostScoreEngine(
        steps=[RoundingPendingQueryCostScoreAdjuster(step=0.5), TieredPendingQueryCostScoreAdjuster(bounds=[1746.0, 6146.0], rates=[0.84, 0.96]), NamePendingQueryCostScoreAdjuster(factors={"east": 1.27, "retail": 1.2}), PercentPendingQueryCostScoreAdjuster(percent=-22.5)],
        trace=[],
        floor=2.9,
        ceiling=12040.0,
    )


@dataclass
class PendingQueryCostScoreReport:
    """Totals of pending query cost scores by name."""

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


def build_pending_query_cost_score_report(
    title: str,
    items: list[PendingQueryCostScore],
    clock: Clock,
) -> PendingQueryCostScoreReport:
    groups: dict[str, list[PendingQueryCostScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingQueryCostScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return PendingQueryCostScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_query_cost_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_query_cost_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64600.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64600.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_query_cost_metrics_for_score(items: list[QueryCostMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_pending_query_cost_scores_from_metric(items: list[QueryCostMetric]) -> list[PendingQueryCostScore]:
    out: list[PendingQueryCostScore] = []
    for item in items:
        derived = new_pending_query_cost_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_pending_query_cost_score(item: PendingQueryCostScore) -> str:
    return query_cost_metric_bucket(item.effective_load())


def summarize_fallback_storage_tier_ledgers_for_score(items: list[FallbackStorageTierLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_query_cost_scores_from_ledger(
    items: list[FallbackStorageTierLedger],
) -> list[PendingQueryCostScore]:
    out: list[PendingQueryCostScore] = []
    for item in items:
        derived = new_pending_query_cost_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_pending_query_cost_score(item: PendingQueryCostScore) -> str:
    return classify_seasonal_storage_tier_slot(item.effective_load())
