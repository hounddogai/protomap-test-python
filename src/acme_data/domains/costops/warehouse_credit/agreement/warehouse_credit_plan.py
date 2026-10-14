"""Warehouse credit plans: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.request.primary_idle_cluster_request import (
    PrimaryIdleClusterRequest,
    primary_idle_cluster_request_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditPlanStatus(StrEnum):
    """Where a warehouse credit plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WarehouseCreditPlan:
    """One warehouse credit plan, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    column: str
    cost: float
    grace_days: int
    sequence: int
    ceiling: float
    approved: bool
    discount: float
    status: WarehouseCreditPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditPlanStatus) -> bool:
        match self.status:
            case WarehouseCreditPlanStatus.REQUESTED:
                match next_:
                    case WarehouseCreditPlanStatus.REVOKED | WarehouseCreditPlanStatus.EXPIRED:
                        return True
                return False
            case WarehouseCreditPlanStatus.GRANTED:
                return next_ == WarehouseCreditPlanStatus.REVOKED or next_ == WarehouseCreditPlanStatus.EXPIRED
            case WarehouseCreditPlanStatus.REVOKED:
                return next_ == WarehouseCreditPlanStatus.EXPIRED
        return False

    def move_to(self, next_: WarehouseCreditPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'warehouse credit plan'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.grace_days) - self.discount, 2)

    def copy(self) -> WarehouseCreditPlan:
        return WarehouseCreditPlan(
            code=self.code,
            title=self.title,
            score=self.score,
            column=self.column,
            cost=self.cost,
            grace_days=self.grace_days,
            sequence=self.sequence,
            ceiling=self.ceiling,
            approved=self.approved,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_warehouse_credit_plan(code: str, title: str) -> WarehouseCreditPlan:
    """Starts a warehouse credit plan in status requested."""
    return WarehouseCreditPlan(
        code=code,
        title=title,
        score=0.0,
        column="",
        cost=0.0,
        grace_days=0,
        sequence=0,
        ceiling=0.0,
        approved=False,
        discount=0.0,
        status=WarehouseCreditPlanStatus.REQUESTED,
    )


class WarehouseCreditPlanStore(Protocol):
    """Keeps warehouse credit plans by code."""

    def find(self, code: str) -> WarehouseCreditPlan | None: ...

    def save(self, item: WarehouseCreditPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditPlan]: ...


@dataclass
class MemoryWarehouseCreditPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditPlan]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditPlan) -> None:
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

    def list(self) -> list[WarehouseCreditPlan]:
        out: list[WarehouseCreditPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_plan_store() -> WarehouseCreditPlanStore:
    return MemoryWarehouseCreditPlanStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditPlanStore
    entries: dict[str, WarehouseCreditPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditPlan]:
        return self.inner.list()


def new_cached_warehouse_credit_plan_store(
    inner: MemoryWarehouseCreditPlanStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditPlanStore:
    return CachedWarehouseCreditPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditPlanQuery:
    """Selects warehouse credit plans. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditPlan]) -> list[WarehouseCreditPlan]:
        matched: list[WarehouseCreditPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_plans(
    store: WarehouseCreditPlanStore,
    query: WarehouseCreditPlanQuery,
) -> list[WarehouseCreditPlan]:
    return query.apply(store.list())


class WarehouseCreditPlanFactor(Protocol):
    """One step of the warehouse credit plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditPlan, value: float) -> float: ...


@dataclass
class CapWarehouseCreditPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWarehouseCreditPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWarehouseCreditPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WarehouseCreditPlanCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: WarehouseCreditPlan, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TitleWarehouseCreditPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WarehouseCreditPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WarehouseCreditPlanEngine:
    """Runs the warehouse credit plan steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditPlan) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_plan_engine() -> WarehouseCreditPlanEngine:
    return WarehouseCreditPlanEngine(
        steps=[CapWarehouseCreditPlanAdjuster(cap=4248.0), PercentWarehouseCreditPlanAdjuster(percent=-16.9), TieredWarehouseCreditPlanAdjuster(bounds=[5289.0, 5339.0, 5409.0], rates=[0.95, 0.98, 0.98]), WarehouseCreditPlanCeilingOffsetAdjuster(weight=0.76), TitleWarehouseCreditPlanAdjuster(factors={"central": 1.28})],
        trace=[],
        floor=1.6,
        ceiling=64784.8,
    )


@dataclass
class WarehouseCreditPlanReport:
    """Totals of warehouse credit plans by title."""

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


def build_warehouse_credit_plan_report(
    title: str,
    items: list[WarehouseCreditPlan],
    clock: Clock,
) -> WarehouseCreditPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_warehouse_credit_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def warehouse_credit_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_primary_idle_cluster_requests_for_plan(items: list[PrimaryIdleClusterRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_warehouse_credit_plans_from_request(items: list[PrimaryIdleClusterRequest]) -> list[WarehouseCreditPlan]:
    out: list[WarehouseCreditPlan] = []
    for item in items:
        derived = new_warehouse_credit_plan(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def project_warehouse_credit_plan(item: WarehouseCreditPlan) -> str:
    return primary_idle_cluster_request_bucket(item.projected_value())
