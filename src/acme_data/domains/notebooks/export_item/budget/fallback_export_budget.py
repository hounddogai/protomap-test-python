"""Fallback export budgets: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.budget.global_parameter_budget import GlobalParameterBudget
from acme_data.domains.notebooks.parameter.budget.parameter_cycle import parameter_cycle_bucket
from acme_data.domains.notebooks.snapshot.budget.manual_snapshot_proposal import (
    ManualSnapshotProposal,
    manual_snapshot_proposal_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackExportBudgetStatus(StrEnum):
    """Where a fallback export budget is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackExportBudget:
    """A fallback export budget. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    priority: int
    minimum: float
    cost: float
    status: FallbackExportBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExportBudgetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackExportBudgetStatus) -> bool:
        match self.status:
            case FallbackExportBudgetStatus.IDLE:
                return next_ == FallbackExportBudgetStatus.READY
            case FallbackExportBudgetStatus.WARMING:
                return next_ == FallbackExportBudgetStatus.READY
            case FallbackExportBudgetStatus.READY:
                match next_:
                    case FallbackExportBudgetStatus.DRAINING:
                        return True
                return False
            case FallbackExportBudgetStatus.DRAINING:
                match next_:
                    case FallbackExportBudgetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackExportBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback export budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback export budget'} {self.code}"

    def effective_total(self) -> float:
        return round(self.minimum * float(self.priority), 2)

    def copy(self) -> FallbackExportBudget:
        return FallbackExportBudget(
            code=self.code,
            name=self.name,
            visible=self.visible,
            priority=self.priority,
            minimum=self.minimum,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_export_budget(code: str, name: str) -> FallbackExportBudget:
    """Starts a fallback export budget in status idle."""
    return FallbackExportBudget(
        code=code,
        name=name,
        visible=False,
        priority=0,
        minimum=0.0,
        cost=0.0,
        status=FallbackExportBudgetStatus.IDLE,
    )


class FallbackExportBudgetStore(Protocol):
    """Keeps fallback export budgets by code."""

    def find(self, code: str) -> FallbackExportBudget | None: ...

    def save(self, item: FallbackExportBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExportBudget]: ...


@dataclass
class MemoryFallbackExportBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExportBudget]
    order: list[str]

    def find(self, code: str) -> FallbackExportBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExportBudget) -> None:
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

    def list(self) -> list[FallbackExportBudget]:
        out: list[FallbackExportBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_export_budget_store() -> FallbackExportBudgetStore:
    return MemoryFallbackExportBudgetStore(items={}, order=[])


@dataclass
class CachedFallbackExportBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExportBudgetStore
    entries: dict[str, FallbackExportBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExportBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExportBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExportBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExportBudget]:
        return self.inner.list()


def new_cached_fallback_export_budget_store(
    inner: MemoryFallbackExportBudgetStore,
    ttl: int,
    clock: Clock,
) -> FallbackExportBudgetStore:
    return CachedFallbackExportBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExportBudgetQuery:
    """Selects fallback export budgets. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExportBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExportBudget]) -> list[FallbackExportBudget]:
        matched: list[FallbackExportBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_export_budgets(
    store: FallbackExportBudgetStore,
    query: FallbackExportBudgetQuery,
) -> list[FallbackExportBudget]:
    return query.apply(store.list())


class FallbackExportBudgetAdjuster(Protocol):
    """One step of the fallback export budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExportBudget, value: float) -> float: ...


@dataclass
class CapFallbackExportBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackExportBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackExportBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackExportBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredFallbackExportBudgetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackExportBudget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackExportBudgetPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: FallbackExportBudget, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumFallbackExportBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackExportBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackExportBudgetEngine:
    """Runs the fallback export budget steps in order and keeps a trace of each."""

    steps: list[FallbackExportBudgetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackExportBudget) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackExportBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_export_budget_engine() -> FallbackExportBudgetEngine:
    return FallbackExportBudgetEngine(
        steps=[CapFallbackExportBudgetAdjuster(cap=16644.0), RoundingFallbackExportBudgetAdjuster(step=1.0), TieredFallbackExportBudgetAdjuster(bounds=[2437.0, 3492.0, 6576.0, 6739.0], rates=[0.9, 0.94, 1.1, 1.0]), FallbackExportBudgetPriorityOffsetAdjuster(weight=0.73), MinimumFallbackExportBudgetAdjuster(minimum=17.6)],
        trace=[],
        floor=4.7,
        ceiling=46170.9,
    )


@dataclass
class FallbackExportBudgetView:
    """How screens and exports show a fallback export budget."""

    code_text: str
    name_text: str
    visible: str
    priority: str
    minimum: str
    cost: str
    status_label: str


def to_fallback_export_budget_view(item: FallbackExportBudget) -> FallbackExportBudgetView:
    return FallbackExportBudgetView(
        code_text=item.code,
        name_text=item.name,
        visible=f"{item.visible}",
        priority=str(item.priority),
        minimum=format(item.minimum, ".2f"),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_export_budget_views(items: list[FallbackExportBudget]) -> list[FallbackExportBudgetView]:
    views: list[FallbackExportBudgetView] = []
    for item in items:
        views.append(to_fallback_export_budget_view(item))
    return views


def sum_fallback_export_budget_view(view: FallbackExportBudgetView) -> float:
    parsed_priority = int(view.priority)
    parsed_minimum = float(view.minimum)
    parsed_cost = float(view.cost)
    return float(parsed_priority) + parsed_minimum + parsed_cost


@dataclass
class FallbackExportBudgetReport:
    """Totals of fallback export budgets by name."""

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


def build_fallback_export_budget_report(
    title: str,
    items: list[FallbackExportBudget],
    clock: Clock,
) -> FallbackExportBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackExportBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_fallback_export_budget_code(code: str) -> str:
    """Puts a fallback export budget code in its canonical FEB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FEB-"):
        return clean
    return f"FEB-{clean.replace(' ', '-')}"


def fallback_export_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_fallback_export_budget(score: float) -> str:
    """Names the band a fallback export budget score falls in."""
    if score < 20.1:
        return "ok"
    if score < 57.5:
        return "minimal"
    return "low"


def fallback_export_budget_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_manual_snapshot_proposals_for_budget(items: list[ManualSnapshotProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_fallback_export_budgets_from_proposal(items: list[ManualSnapshotProposal]) -> list[FallbackExportBudget]:
    out: list[FallbackExportBudget] = []
    for item in items:
        derived = new_fallback_export_budget(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_fallback_export_budget(item: FallbackExportBudget) -> float:
    return manual_snapshot_proposal_weight(8, True)


def summarize_global_parameter_budgets_for_budget(items: list[GlobalParameterBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_fallback_export_budgets_from_budget(items: list[GlobalParameterBudget]) -> list[FallbackExportBudget]:
    out: list[FallbackExportBudget] = []
    for item in items:
        derived = new_fallback_export_budget(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_fallback_export_budget_extra(item: FallbackExportBudget) -> str:
    return parameter_cycle_bucket(item.effective_total())
