"""Weighted dimension plans: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedDimensionPlanStatus(StrEnum):
    """Where a weighted dimension plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedDimensionPlan:
    """A weighted dimension plan. Its code is unique within a tenant."""

    code: str
    name: str
    external_ref: str
    schema_version: int
    freshness_hours: int
    amount: float
    approved: bool
    partition: str
    status: WeightedDimensionPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDimensionPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedDimensionPlanStatus) -> bool:
        match self.status:
            case WeightedDimensionPlanStatus.DRAFT:
                match next_:
                    case WeightedDimensionPlanStatus.PENDING | WeightedDimensionPlanStatus.ACTIVE:
                        return True
                return False
            case WeightedDimensionPlanStatus.PENDING:
                match next_:
                    case WeightedDimensionPlanStatus.SUSPENDED | WeightedDimensionPlanStatus.CLOSED:
                        return True
                return False
            case WeightedDimensionPlanStatus.ACTIVE:
                match next_:
                    case WeightedDimensionPlanStatus.CLOSED:
                        return True
                return False
            case WeightedDimensionPlanStatus.SUSPENDED:
                return next_ == WeightedDimensionPlanStatus.CLOSED
        return False

    def move_to(self, next_: WeightedDimensionPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dimension plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(float(self.schema_version) + self.amount, 2)

    def copy(self) -> WeightedDimensionPlan:
        return WeightedDimensionPlan(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            schema_version=self.schema_version,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            approved=self.approved,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_dimension_plan(code: str, name: str) -> WeightedDimensionPlan:
    """Starts a weighted dimension plan in status draft."""
    return WeightedDimensionPlan(
        code=code,
        name=name,
        external_ref="",
        schema_version=0,
        freshness_hours=0,
        amount=0.0,
        approved=False,
        partition="",
        status=WeightedDimensionPlanStatus.DRAFT,
    )


class WeightedDimensionPlanStore(Protocol):
    """Keeps weighted dimension plans by code."""

    def find(self, code: str) -> WeightedDimensionPlan | None: ...

    def save(self, item: WeightedDimensionPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDimensionPlan]: ...


@dataclass
class MemoryWeightedDimensionPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDimensionPlan]
    order: list[str]

    def find(self, code: str) -> WeightedDimensionPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDimensionPlan) -> None:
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

    def list(self) -> list[WeightedDimensionPlan]:
        out: list[WeightedDimensionPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dimension_plan_store() -> WeightedDimensionPlanStore:
    return MemoryWeightedDimensionPlanStore(items={}, order=[])


@dataclass
class CachedWeightedDimensionPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDimensionPlanStore
    entries: dict[str, WeightedDimensionPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDimensionPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDimensionPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDimensionPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDimensionPlan]:
        return self.inner.list()


def new_cached_weighted_dimension_plan_store(
    inner: MemoryWeightedDimensionPlanStore,
    ttl: int,
    clock: Clock,
) -> WeightedDimensionPlanStore:
    return CachedWeightedDimensionPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDimensionPlanQuery:
    """Selects weighted dimension plans. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDimensionPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDimensionPlan]) -> list[WeightedDimensionPlan]:
        matched: list[WeightedDimensionPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dimension_plans(
    store: WeightedDimensionPlanStore,
    query: WeightedDimensionPlanQuery,
) -> list[WeightedDimensionPlan]:
    return query.apply(store.list())


@dataclass
class WeightedDimensionPlanReport:
    """Totals of weighted dimension plans by name."""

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


def build_weighted_dimension_plan_report(
    title: str,
    items: list[WeightedDimensionPlan],
    clock: Clock,
) -> WeightedDimensionPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedDimensionPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_weighted_dimension_plan(score: float) -> str:
    """Names the band a weighted dimension plan score falls in."""
    if score < 1.6:
        return "high"
    if score < 25.9:
        return "watch"
    return "low"


def normalize_weighted_dimension_plan_code(code: str) -> str:
    """Puts a weighted dimension plan code in its canonical WDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDP-"):
        return clean
    return f"WDP-{clean.replace(' ', '-')}"


def weighted_dimension_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
