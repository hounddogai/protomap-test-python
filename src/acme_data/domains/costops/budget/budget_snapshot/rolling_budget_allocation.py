"""Rolling budget allocations: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.mapping.regional_budget_forecast import (
    RegionalBudgetForecast,
    classify_regional_budget_forecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingBudgetAllocationStatus(StrEnum):
    """Where a rolling budget allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingBudgetAllocation:
    """One rolling budget allocation, with what the planners need to act on it."""

    code: str
    label: str
    pinned: bool
    watermark: int
    freshness_hours: int
    reviewer: str
    grace_days: int
    weight: float
    tags: list[str]
    threshold: float
    status: RollingBudgetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBudgetAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingBudgetAllocationStatus) -> bool:
        match self.status:
            case RollingBudgetAllocationStatus.PLANNED:
                return next_ == RollingBudgetAllocationStatus.SCHEDULED or next_ == RollingBudgetAllocationStatus.COMPLETED
            case RollingBudgetAllocationStatus.SCHEDULED:
                return next_ == RollingBudgetAllocationStatus.IN_PROGRESS or next_ == RollingBudgetAllocationStatus.COMPLETED
            case RollingBudgetAllocationStatus.IN_PROGRESS:
                match next_:
                    case RollingBudgetAllocationStatus.CANCELLED:
                        return True
                return False
            case RollingBudgetAllocationStatus.COMPLETED:
                return next_ == RollingBudgetAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: RollingBudgetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling budget allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(self.threshold + self.weight, 2)

    def copy(self) -> RollingBudgetAllocation:
        return RollingBudgetAllocation(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            watermark=self.watermark,
            freshness_hours=self.freshness_hours,
            reviewer=self.reviewer,
            grace_days=self.grace_days,
            weight=self.weight,
            tags=self.tags,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_budget_allocation(code: str, label: str) -> RollingBudgetAllocation:
    """Starts a rolling budget allocation in status planned."""
    return RollingBudgetAllocation(
        code=code,
        label=label,
        pinned=False,
        watermark=0,
        freshness_hours=0,
        reviewer="",
        grace_days=0,
        weight=0.0,
        tags=[],
        threshold=0.0,
        status=RollingBudgetAllocationStatus.PLANNED,
    )


class RollingBudgetAllocationStore(Protocol):
    """Keeps rolling budget allocations by code."""

    def find(self, code: str) -> RollingBudgetAllocation | None: ...

    def save(self, item: RollingBudgetAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingBudgetAllocation]: ...


@dataclass
class MemoryRollingBudgetAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingBudgetAllocation]
    order: list[str]

    def find(self, code: str) -> RollingBudgetAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingBudgetAllocation) -> None:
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

    def list(self) -> list[RollingBudgetAllocation]:
        out: list[RollingBudgetAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_budget_allocation_store() -> RollingBudgetAllocationStore:
    return MemoryRollingBudgetAllocationStore(items={}, order=[])


@dataclass
class CachedRollingBudgetAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingBudgetAllocationStore
    entries: dict[str, RollingBudgetAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingBudgetAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingBudgetAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingBudgetAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingBudgetAllocation]:
        return self.inner.list()


def new_cached_rolling_budget_allocation_store(
    inner: MemoryRollingBudgetAllocationStore,
    ttl: int,
    clock: Clock,
) -> RollingBudgetAllocationStore:
    return CachedRollingBudgetAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingBudgetAllocationQuery:
    """Selects rolling budget allocations. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingBudgetAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingBudgetAllocation]) -> list[RollingBudgetAllocation]:
        matched: list[RollingBudgetAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_budget_allocations(
    store: RollingBudgetAllocationStore,
    query: RollingBudgetAllocationQuery,
) -> list[RollingBudgetAllocation]:
    return query.apply(store.list())


@dataclass
class RollingBudgetAllocationView:
    """How screens and exports show a rolling budget allocation."""

    code: str
    label: str
    pinned: str
    watermark_text: str
    freshness_hours: str
    reviewer_text: str
    grace_days: str
    weight: str
    threshold: str
    status_label: str


def to_rolling_budget_allocation_view(item: RollingBudgetAllocation) -> RollingBudgetAllocationView:
    return RollingBudgetAllocationView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 40),
        pinned=f"{item.pinned}",
        watermark_text=str(item.watermark),
        freshness_hours=str(item.freshness_hours),
        reviewer_text=item.reviewer,
        grace_days=str(item.grace_days),
        weight=format(item.weight, ".2f"),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_budget_allocation_views(items: list[RollingBudgetAllocation]) -> list[RollingBudgetAllocationView]:
    views: list[RollingBudgetAllocationView] = []
    for item in items:
        views.append(to_rolling_budget_allocation_view(item))
    return views


def sum_rolling_budget_allocation_view(view: RollingBudgetAllocationView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_watermark) + float(parsed_freshness_hours) + float(parsed_grace_days)


@dataclass
class RollingBudgetAllocationReport:
    """Totals of rolling budget allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rolling_budget_allocation_report(
    title: str,
    items: list[RollingBudgetAllocation],
    clock: Clock,
) -> RollingBudgetAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingBudgetAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_budget_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_rolling_budget_allocation(score: float) -> str:
    """Names the band a rolling budget allocation score falls in."""
    if score < 31.7:
        return "low"
    if score < 80.4:
        return "high"
    if score < 81.2:
        return "ok"
    if score < 92.8:
        return "watch"
    return "minimal"


def probe_rolling_budget_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-budget-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_budget_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6252.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6252.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_budget_forecasts_for_allocation(items: list[RegionalBudgetForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_rolling_budget_allocations_from_forecast(
    items: list[RegionalBudgetForecast],
) -> list[RollingBudgetAllocation]:
    out: list[RollingBudgetAllocation] = []
    for item in items:
        derived = new_rolling_budget_allocation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_rolling_budget_allocation(item: RollingBudgetAllocation) -> str:
    return classify_regional_budget_forecast(item.net_volume())
