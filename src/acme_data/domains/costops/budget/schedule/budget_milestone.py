"""Budget milestones: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.score.batched_chargeback_cycle import batched_chargeback_cycle_weight
from acme_data.domains.costops.chargeback.score.chargeback_threshold import ChargebackThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BudgetMilestoneStatus(StrEnum):
    """Where a budget milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BudgetMilestone:
    """One budget milestone, with what the planners need to act on it."""

    code: str
    title: str
    amount: float
    attempts: int
    contact_email: str
    status: BudgetMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BudgetMilestoneStatus) -> bool:
        match self.status:
            case BudgetMilestoneStatus.PLANNED:
                match next_:
                    case BudgetMilestoneStatus.COMPLETED:
                        return True
                return False
            case BudgetMilestoneStatus.SCHEDULED:
                return next_ == BudgetMilestoneStatus.CANCELLED
            case BudgetMilestoneStatus.IN_PROGRESS:
                match next_:
                    case BudgetMilestoneStatus.COMPLETED | BudgetMilestoneStatus.CANCELLED:
                        return True
                return False
            case BudgetMilestoneStatus.COMPLETED:
                match next_:
                    case BudgetMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(self.amount - float(self.attempts), 2)

    def copy(self) -> BudgetMilestone:
        return BudgetMilestone(
            code=self.code,
            title=self.title,
            amount=self.amount,
            attempts=self.attempts,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_budget_milestone(code: str, title: str) -> BudgetMilestone:
    """Starts a budget milestone in status planned."""
    return BudgetMilestone(
        code=code,
        title=title,
        amount=0.0,
        attempts=0,
        contact_email="",
        status=BudgetMilestoneStatus.PLANNED,
    )


class BudgetMilestoneStore(Protocol):
    """Keeps budget milestones by code."""

    def find(self, code: str) -> BudgetMilestone | None: ...

    def save(self, item: BudgetMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetMilestone]: ...


@dataclass
class MemoryBudgetMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetMilestone]
    order: list[str]

    def find(self, code: str) -> BudgetMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetMilestone) -> None:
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

    def list(self) -> list[BudgetMilestone]:
        out: list[BudgetMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_milestone_store() -> BudgetMilestoneStore:
    return MemoryBudgetMilestoneStore(items={}, order=[])


@dataclass
class CachedBudgetMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetMilestoneStore
    entries: dict[str, BudgetMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetMilestone]:
        return self.inner.list()


def new_cached_budget_milestone_store(
    inner: MemoryBudgetMilestoneStore,
    ttl: int,
    clock: Clock,
) -> BudgetMilestoneStore:
    return CachedBudgetMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetMilestoneQuery:
    """Selects budget milestones. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetMilestone]) -> list[BudgetMilestone]:
        matched: list[BudgetMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_milestones(store: BudgetMilestoneStore, query: BudgetMilestoneQuery) -> list[BudgetMilestone]:
    return query.apply(store.list())


class BudgetMilestoneStep(Protocol):
    """One step of the budget milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetMilestone, value: float) -> float: ...


@dataclass
class FlaggedBudgetMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBudgetMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleBudgetMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: BudgetMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BudgetMilestoneEngine:
    """Runs the budget milestone steps in order and keeps a trace of each."""

    steps: list[BudgetMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BudgetMilestone) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BudgetMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_budget_milestone_engine(flags: Registry) -> BudgetMilestoneEngine:
    return BudgetMilestoneEngine(
        steps=[FlaggedBudgetMilestoneAdjuster(flags=flags, flag="budget-milestone-adaptive", percent=-0.2), MinimumBudgetMilestoneAdjuster(minimum=9.3), TitleBudgetMilestoneAdjuster(factors={"south": 0.75})],
        trace=[],
        floor=4.4,
        ceiling=62546.7,
    )


@dataclass
class BudgetMilestoneView:
    """How screens and exports show a budget milestone."""

    code: str
    title: str
    amount: str
    attempts: str
    contact_email_text: str
    status_label: str


def to_budget_milestone_view(item: BudgetMilestone) -> BudgetMilestoneView:
    return BudgetMilestoneView(
        code=item.code,
        title=item.title,
        amount=format(item.amount, ".2f"),
        attempts=str(item.attempts),
        contact_email_text=truncate(item.contact_email, 40),
        status_label=f"{item.status}".upper(),
    )


def to_budget_milestone_views(items: list[BudgetMilestone]) -> list[BudgetMilestoneView]:
    views: list[BudgetMilestoneView] = []
    for item in items:
        views.append(to_budget_milestone_view(item))
    return views


def sum_budget_milestone_view(view: BudgetMilestoneView) -> float:
    parsed_amount = float(view.amount)
    parsed_attempts = int(view.attempts)
    return parsed_amount + float(parsed_attempts)


def budget_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_budget_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_chargeback_thresholds_for_milestone(items: list[ChargebackThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_budget_milestones_from_threshold(items: list[ChargebackThreshold]) -> list[BudgetMilestone]:
    out: list[BudgetMilestone] = []
    for item in items:
        derived = new_budget_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_budget_milestone(item: BudgetMilestone) -> float:
    return batched_chargeback_cycle_weight(6, True)
