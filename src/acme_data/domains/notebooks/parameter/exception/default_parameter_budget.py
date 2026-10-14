"""Default parameter budgets: the record, its stores, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.proposal.default_cell_run_estimate import (
    DefaultCellRunEstimate,
    normalize_default_cell_run_estimate_code,
)
from acme_data.domains.notebooks.notebook.claim.batched_notebook_draft import (
    BatchedNotebookDraft,
    normalize_batched_notebook_draft_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultParameterBudgetStatus(StrEnum):
    """Where a default parameter budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultParameterBudget:
    """One default parameter budget, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    owner_team: str
    notes: str
    budget: float
    checksum: str
    weight: float
    approved: bool
    status: DefaultParameterBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultParameterBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultParameterBudgetStatus) -> bool:
        match self.status:
            case DefaultParameterBudgetStatus.OPEN:
                return next_ == DefaultParameterBudgetStatus.REOPENED
            case DefaultParameterBudgetStatus.IN_REVIEW:
                match next_:
                    case DefaultParameterBudgetStatus.ARCHIVED:
                        return True
                return False
            case DefaultParameterBudgetStatus.RESOLVED:
                return next_ == DefaultParameterBudgetStatus.REOPENED or next_ == DefaultParameterBudgetStatus.ARCHIVED
            case DefaultParameterBudgetStatus.REOPENED:
                return next_ == DefaultParameterBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultParameterBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default parameter budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(self.weight + float(self.sequence), 2)

    def copy(self) -> DefaultParameterBudget:
        return DefaultParameterBudget(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            owner_team=self.owner_team,
            notes=self.notes,
            budget=self.budget,
            checksum=self.checksum,
            weight=self.weight,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_parameter_budget(code: str, name: str) -> DefaultParameterBudget:
    """Starts a default parameter budget in status open."""
    return DefaultParameterBudget(
        code=code,
        name=name,
        sequence=0,
        owner_team="",
        notes="",
        budget=0.0,
        checksum="",
        weight=0.0,
        approved=False,
        status=DefaultParameterBudgetStatus.OPEN,
    )


class DefaultParameterBudgetStore(Protocol):
    """Keeps default parameter budgets by code."""

    def find(self, code: str) -> DefaultParameterBudget | None: ...

    def save(self, item: DefaultParameterBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultParameterBudget]: ...


@dataclass
class MemoryDefaultParameterBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultParameterBudget]
    order: list[str]

    def find(self, code: str) -> DefaultParameterBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultParameterBudget) -> None:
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

    def list(self) -> list[DefaultParameterBudget]:
        out: list[DefaultParameterBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_parameter_budget_store() -> DefaultParameterBudgetStore:
    return MemoryDefaultParameterBudgetStore(items={}, order=[])


@dataclass
class CachedDefaultParameterBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultParameterBudgetStore
    entries: dict[str, DefaultParameterBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultParameterBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultParameterBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultParameterBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultParameterBudget]:
        return self.inner.list()


def new_cached_default_parameter_budget_store(
    inner: MemoryDefaultParameterBudgetStore,
    ttl: int,
    clock: Clock,
) -> DefaultParameterBudgetStore:
    return CachedDefaultParameterBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultParameterBudgetQuery:
    """Selects default parameter budgets. Empty fields match all."""

    owner_team: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultParameterBudget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultParameterBudget]) -> list[DefaultParameterBudget]:
        matched: list[DefaultParameterBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_parameter_budgets(
    store: DefaultParameterBudgetStore,
    query: DefaultParameterBudgetQuery,
) -> list[DefaultParameterBudget]:
    return query.apply(store.list())


class DefaultParameterBudgetModifier(Protocol):
    """One step of the default parameter budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultParameterBudget, value: float) -> float: ...


@dataclass
class MinimumDefaultParameterBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultParameterBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultParameterBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultParameterBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDefaultParameterBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultParameterBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultParameterBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultParameterBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultParameterBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultParameterBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultParameterBudgetSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: DefaultParameterBudget, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class DefaultParameterBudgetEngine:
    """Runs the default parameter budget steps in order and keeps a trace of each."""

    steps: list[DefaultParameterBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultParameterBudget) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultParameterBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_parameter_budget_engine(flags: Registry) -> DefaultParameterBudgetEngine:
    return DefaultParameterBudgetEngine(
        steps=[MinimumDefaultParameterBudgetAdjuster(minimum=7.6), RoundingDefaultParameterBudgetAdjuster(step=0.25), CapDefaultParameterBudgetAdjuster(cap=27980.0), FlaggedDefaultParameterBudgetAdjuster(flags=flags, flag="default-parameter-budget-lenient", percent=2.7), TieredDefaultParameterBudgetAdjuster(bounds=[5684.0, 8192.0], rates=[0.82, 0.9]), DefaultParameterBudgetSequenceOffsetAdjuster(weight=1.76)],
        trace=[],
        floor=4.9,
        ceiling=50963.0,
    )


def default_parameter_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def default_parameter_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43716.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43716.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_notebook_drafts_for_budget(items: list[BatchedNotebookDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_default_parameter_budgets_from_draft(items: list[BatchedNotebookDraft]) -> list[DefaultParameterBudget]:
    out: list[DefaultParameterBudget] = []
    for item in items:
        derived = new_default_parameter_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_default_parameter_budget(item: DefaultParameterBudget) -> str:
    return normalize_batched_notebook_draft_code(item.code)


def summarize_default_cell_run_estimates_for_budget(items: list[DefaultCellRunEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_default_parameter_budgets_from_estimate(
    items: list[DefaultCellRunEstimate],
) -> list[DefaultParameterBudget]:
    out: list[DefaultParameterBudget] = []
    for item in items:
        derived = new_default_parameter_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_default_parameter_budget(item: DefaultParameterBudget) -> str:
    return normalize_default_cell_run_estimate_code(item.code)
