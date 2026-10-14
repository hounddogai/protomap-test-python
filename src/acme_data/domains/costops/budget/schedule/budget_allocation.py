"""Budget allocations: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.variance.adaptive_idle_cluster_summary import AdaptiveIdleClusterSummary
from acme_data.domains.costops.idle_cluster.variance.regional_idle_cluster_variance import (
    classify_regional_idle_cluster_variance,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetAllocationStatus(StrEnum):
    """Where a budget allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BudgetAllocation:
    """A budget allocation. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    margin: float
    timezone: str
    grace_days: int
    ceiling: float
    status: BudgetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BudgetAllocationStatus) -> bool:
        match self.status:
            case BudgetAllocationStatus.PLANNED:
                return next_ == BudgetAllocationStatus.SCHEDULED or next_ == BudgetAllocationStatus.COMPLETED
            case BudgetAllocationStatus.SCHEDULED:
                match next_:
                    case BudgetAllocationStatus.IN_PROGRESS:
                        return True
                return False
            case BudgetAllocationStatus.IN_PROGRESS:
                match next_:
                    case BudgetAllocationStatus.CANCELLED:
                        return True
                return False
            case BudgetAllocationStatus.COMPLETED:
                match next_:
                    case BudgetAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'budget allocation'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.grace_days) - self.ceiling, 2)

    def copy(self) -> BudgetAllocation:
        return BudgetAllocation(
            code=self.code,
            title=self.title,
            currency=self.currency,
            margin=self.margin,
            timezone=self.timezone,
            grace_days=self.grace_days,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_budget_allocation(code: str, title: str) -> BudgetAllocation:
    """Starts a budget allocation in status planned."""
    return BudgetAllocation(
        code=code,
        title=title,
        currency="",
        margin=0.0,
        timezone="",
        grace_days=0,
        ceiling=0.0,
        status=BudgetAllocationStatus.PLANNED,
    )


class BudgetAllocationRule(Protocol):
    """A rule a budget allocation must pass. Check returns its problems, or none."""

    def check(self, item: BudgetAllocation) -> list[str]: ...


@dataclass
class BudgetAllocationRequiredCodeRule:
    message: str

    def check(self, item: BudgetAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetAllocationMarginRangeRule:
    min: float
    max: float

    def check(self, item: BudgetAllocation) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class BudgetAllocationCodePrefixRule:
    prefix: str

    def check(self, item: BudgetAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetAllocationAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: BudgetAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is duplicated"]
        return []


@dataclass
class BudgetAllocationTimezoneLengthRule:
    max_length: int

    def check(self, item: BudgetAllocation) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetAllocationValidator:
    """Runs every rule of a budget allocation."""

    rules: list[BudgetAllocationRule]

    def validate(self, item: BudgetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_allocation_validator() -> BudgetAllocationValidator:
    return BudgetAllocationValidator(
        rules=[BudgetAllocationRequiredCodeRule(message="budget allocation needs an entry"), BudgetAllocationMarginRangeRule(min=3.9, max=4009.9), BudgetAllocationCodePrefixRule(prefix="REF"), BudgetAllocationAllowedCurrencyRule(allowed=["scheduled", "default"]), BudgetAllocationTimezoneLengthRule(max_length=64)],
    )


class BudgetAllocationStore(Protocol):
    """Keeps budget allocations by code."""

    def find(self, code: str) -> BudgetAllocation | None: ...

    def save(self, item: BudgetAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetAllocation]: ...


@dataclass
class MemoryBudgetAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetAllocation]
    order: list[str]

    def find(self, code: str) -> BudgetAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetAllocation) -> None:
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

    def list(self) -> list[BudgetAllocation]:
        out: list[BudgetAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_allocation_store() -> BudgetAllocationStore:
    return MemoryBudgetAllocationStore(items={}, order=[])


@dataclass
class CachedBudgetAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetAllocationStore
    entries: dict[str, BudgetAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetAllocation]:
        return self.inner.list()


def new_cached_budget_allocation_store(
    inner: MemoryBudgetAllocationStore,
    ttl: int,
    clock: Clock,
) -> BudgetAllocationStore:
    return CachedBudgetAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetAllocationQuery:
    """Selects budget allocations. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetAllocation) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetAllocation]) -> list[BudgetAllocation]:
        matched: list[BudgetAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_allocations(store: BudgetAllocationStore, query: BudgetAllocationQuery) -> list[BudgetAllocation]:
    return query.apply(store.list())


class BudgetAllocationFactor(Protocol):
    """One step of the budget allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetAllocation, value: float) -> float: ...


@dataclass
class CapBudgetAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BudgetAllocationCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: BudgetAllocation, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class MinimumBudgetAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBudgetAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentBudgetAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BudgetAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetAllocationEngine:
    """Runs the budget allocation steps in order and keeps a trace of each."""

    steps: list[BudgetAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetAllocation) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[BudgetAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_allocation_engine(flags: Registry) -> BudgetAllocationEngine:
    return BudgetAllocationEngine(
        steps=[CapBudgetAllocationAdjuster(cap=22543.0), BudgetAllocationCeilingOffsetAdjuster(weight=1.19), MinimumBudgetAllocationAdjuster(minimum=14.0), FlaggedBudgetAllocationAdjuster(flags=flags, flag="budget-allocation-capped", percent=-0.3), PercentBudgetAllocationAdjuster(percent=-20.2)],
        trace=[],
        floor=0.1,
        ceiling=77807.2,
    )


@dataclass
class BudgetAllocationView:
    """How screens and exports show a budget allocation."""

    code: str
    title: str
    currency: str
    margin_text: str
    timezone: str
    grace_days: str
    ceiling: str
    status_label: str


def to_budget_allocation_view(item: BudgetAllocation) -> BudgetAllocationView:
    return BudgetAllocationView(
        code=item.code,
        title=item.title,
        currency=truncate(item.currency, 80),
        margin_text=format(item.margin, ".2f"),
        timezone=item.timezone,
        grace_days=str(item.grace_days),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_budget_allocation_views(items: list[BudgetAllocation]) -> list[BudgetAllocationView]:
    views: list[BudgetAllocationView] = []
    for item in items:
        views.append(to_budget_allocation_view(item))
    return views


def sum_budget_allocation_view(view: BudgetAllocationView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_grace_days = int(view.grace_days)
    parsed_ceiling = float(view.ceiling)
    return parsed_margin + float(parsed_grace_days) + parsed_ceiling


@dataclass
class BudgetAllocationReport:
    """Totals of budget allocations by title."""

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


def build_budget_allocation_report(
    title: str,
    items: list[BudgetAllocation],
    clock: Clock,
) -> BudgetAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BudgetAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def budget_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def budget_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4065.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4065.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_budget_allocation(score: float) -> str:
    """Names the band a budget allocation score falls in."""
    if score < 34.8:
        return "high"
    if score < 41.2:
        return "watch"
    if score < 62.2:
        return "low"
    return "minimal"


def budget_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_idle_cluster_summaries_for_allocation(
    items: list[AdaptiveIdleClusterSummary],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_budget_allocations_from_summary(items: list[AdaptiveIdleClusterSummary]) -> list[BudgetAllocation]:
    out: list[BudgetAllocation] = []
    for item in items:
        derived = new_budget_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_budget_allocation(item: BudgetAllocation) -> str:
    return classify_regional_idle_cluster_variance(item.projected_exposure())
