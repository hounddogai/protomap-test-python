"""Rolling idle cluster scores: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.proposal.seasonal_warehouse_credit_claim import (
    SeasonalWarehouseCreditClaim,
)
from acme_data.domains.costops.warehouse_credit.proposal.warehouse_credit_proposal import (
    normalize_warehouse_credit_proposal_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingIdleClusterScoreStatus(StrEnum):
    """Where a rolling idle cluster score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingIdleClusterScore:
    """A rolling idle cluster score. Its code is unique within a tenant."""

    code: str
    title: str
    created_at: int
    window_days: int
    category: str
    capacity: int
    partition: str
    cost: float
    floor_value: float
    status: RollingIdleClusterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingIdleClusterScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingIdleClusterScoreStatus) -> bool:
        match self.status:
            case RollingIdleClusterScoreStatus.DRAFT:
                match next_:
                    case RollingIdleClusterScoreStatus.PENDING | RollingIdleClusterScoreStatus.ACTIVE:
                        return True
                return False
            case RollingIdleClusterScoreStatus.PENDING:
                match next_:
                    case RollingIdleClusterScoreStatus.ACTIVE | RollingIdleClusterScoreStatus.CLOSED:
                        return True
                return False
            case RollingIdleClusterScoreStatus.ACTIVE:
                return next_ == RollingIdleClusterScoreStatus.SUSPENDED or next_ == RollingIdleClusterScoreStatus.CLOSED
            case RollingIdleClusterScoreStatus.SUSPENDED:
                return next_ == RollingIdleClusterScoreStatus.CLOSED
        return False

    def move_to(self, next_: RollingIdleClusterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling idle cluster score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling idle cluster score'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.window_days) + self.cost, 2)

    def copy(self) -> RollingIdleClusterScore:
        return RollingIdleClusterScore(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            window_days=self.window_days,
            category=self.category,
            capacity=self.capacity,
            partition=self.partition,
            cost=self.cost,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_idle_cluster_score(code: str, title: str) -> RollingIdleClusterScore:
    """Starts a rolling idle cluster score in status draft."""
    return RollingIdleClusterScore(
        code=code,
        title=title,
        created_at=0,
        window_days=0,
        category="",
        capacity=0,
        partition="",
        cost=0.0,
        floor_value=0.0,
        status=RollingIdleClusterScoreStatus.DRAFT,
    )


class RollingIdleClusterScoreStore(Protocol):
    """Keeps rolling idle cluster scores by code."""

    def find(self, code: str) -> RollingIdleClusterScore | None: ...

    def save(self, item: RollingIdleClusterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingIdleClusterScore]: ...


@dataclass
class MemoryRollingIdleClusterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingIdleClusterScore]
    order: list[str]

    def find(self, code: str) -> RollingIdleClusterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingIdleClusterScore) -> None:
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

    def list(self) -> list[RollingIdleClusterScore]:
        out: list[RollingIdleClusterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_idle_cluster_score_store() -> RollingIdleClusterScoreStore:
    return MemoryRollingIdleClusterScoreStore(items={}, order=[])


@dataclass
class CachedRollingIdleClusterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingIdleClusterScoreStore
    entries: dict[str, RollingIdleClusterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingIdleClusterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingIdleClusterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingIdleClusterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingIdleClusterScore]:
        return self.inner.list()


def new_cached_rolling_idle_cluster_score_store(
    inner: MemoryRollingIdleClusterScoreStore,
    ttl: int,
    clock: Clock,
) -> RollingIdleClusterScoreStore:
    return CachedRollingIdleClusterScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingIdleClusterScoreQuery:
    """Selects rolling idle cluster scores. Empty fields match all."""

    category: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingIdleClusterScore) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingIdleClusterScore]) -> list[RollingIdleClusterScore]:
        matched: list[RollingIdleClusterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_idle_cluster_scores(
    store: RollingIdleClusterScoreStore,
    query: RollingIdleClusterScoreQuery,
) -> list[RollingIdleClusterScore]:
    return query.apply(store.list())


class RollingIdleClusterScoreModifier(Protocol):
    """One step of the rolling idle cluster score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingIdleClusterScore, value: float) -> float: ...


@dataclass
class PercentRollingIdleClusterScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingIdleClusterScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingIdleClusterScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingIdleClusterScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingIdleClusterScoreCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: RollingIdleClusterScore, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class RollingIdleClusterScoreEngine:
    """Runs the rolling idle cluster score steps in order and keeps a trace of each."""

    steps: list[RollingIdleClusterScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingIdleClusterScore) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[RollingIdleClusterScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_idle_cluster_score_engine() -> RollingIdleClusterScoreEngine:
    return RollingIdleClusterScoreEngine(
        steps=[PercentRollingIdleClusterScoreAdjuster(percent=-14.4), MinimumRollingIdleClusterScoreAdjuster(minimum=47.0), RollingIdleClusterScoreCapacityOffsetAdjuster(weight=1.76)],
        trace=[],
        floor=4.0,
        ceiling=24013.3,
    )


@dataclass
class RollingIdleClusterScoreView:
    """How screens and exports show a rolling idle cluster score."""

    code: str
    title: str
    created_at_text: str
    window_days: str
    category: str
    capacity: str
    partition: str
    cost: str
    floor_value: str
    status_label: str


def to_rolling_idle_cluster_score_view(item: RollingIdleClusterScore) -> RollingIdleClusterScoreView:
    return RollingIdleClusterScoreView(
        code=item.code,
        title=item.title,
        created_at_text=str(item.created_at),
        window_days=str(item.window_days),
        category=truncate(item.category, 80),
        capacity=str(item.capacity),
        partition=item.partition,
        cost=format(item.cost, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_idle_cluster_score_views(items: list[RollingIdleClusterScore]) -> list[RollingIdleClusterScoreView]:
    views: list[RollingIdleClusterScoreView] = []
    for item in items:
        views.append(to_rolling_idle_cluster_score_view(item))
    return views


def sum_rolling_idle_cluster_score_view(view: RollingIdleClusterScoreView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_window_days = int(view.window_days)
    parsed_capacity = int(view.capacity)
    return float(parsed_created_at) + float(parsed_window_days) + float(parsed_capacity)


@dataclass
class RollingIdleClusterScoreReport:
    """Totals of rolling idle cluster scores by category."""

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


def build_rolling_idle_cluster_score_report(
    title: str,
    items: list[RollingIdleClusterScore],
    clock: Clock,
) -> RollingIdleClusterScoreReport:
    groups: dict[str, list[RollingIdleClusterScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingIdleClusterScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return RollingIdleClusterScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_idle_cluster_score(score: float) -> str:
    """Names the band a rolling idle cluster score score falls in."""
    if score < 64.4:
        return "critical"
    if score < 69.9:
        return "high"
    if score < 96.2:
        return "minimal"
    return "low"


def normalize_rolling_idle_cluster_score_code(code: str) -> str:
    """Puts a rolling idle cluster score code in its canonical RICS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RICS-"):
        return clean
    return f"RICS-{clean.replace(' ', '-')}"


def rolling_idle_cluster_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46029.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46029.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_warehouse_credit_claims_for_score(
    items: list[SeasonalWarehouseCreditClaim],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_rolling_idle_cluster_scores_from_claim(
    items: list[SeasonalWarehouseCreditClaim],
) -> list[RollingIdleClusterScore]:
    out: list[RollingIdleClusterScore] = []
    for item in items:
        derived = new_rolling_idle_cluster_score(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_rolling_idle_cluster_score(item: RollingIdleClusterScore) -> str:
    return normalize_warehouse_credit_proposal_code(item.code)
