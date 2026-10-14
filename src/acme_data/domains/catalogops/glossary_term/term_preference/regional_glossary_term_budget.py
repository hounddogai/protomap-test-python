"""Regional glossary term budgets: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalGlossaryTermBudgetStatus(StrEnum):
    """Where a regional glossary term budget is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalGlossaryTermBudget:
    """A regional glossary term budget as the glossary term team keeps it."""

    code: str
    title: str
    freshness_hours: int
    visible: bool
    priority: int
    column: str
    budget: float
    country: str
    accuracy: float
    notes: str
    approved: bool
    status: RegionalGlossaryTermBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGlossaryTermBudgetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalGlossaryTermBudgetStatus) -> bool:
        match self.status:
            case RegionalGlossaryTermBudgetStatus.PLANNED:
                return next_ == RegionalGlossaryTermBudgetStatus.IN_PROGRESS
            case RegionalGlossaryTermBudgetStatus.SCHEDULED:
                match next_:
                    case RegionalGlossaryTermBudgetStatus.IN_PROGRESS | RegionalGlossaryTermBudgetStatus.CANCELLED:
                        return True
                return False
            case RegionalGlossaryTermBudgetStatus.IN_PROGRESS:
                return next_ == RegionalGlossaryTermBudgetStatus.CANCELLED
            case RegionalGlossaryTermBudgetStatus.COMPLETED:
                match next_:
                    case RegionalGlossaryTermBudgetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalGlossaryTermBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional glossary term budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_volume(self) -> float:
        return round(float(self.priority) * float(self.freshness_hours), 2)

    def copy(self) -> RegionalGlossaryTermBudget:
        return RegionalGlossaryTermBudget(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            priority=self.priority,
            column=self.column,
            budget=self.budget,
            country=self.country,
            accuracy=self.accuracy,
            notes=self.notes,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_glossary_term_budget(code: str, title: str) -> RegionalGlossaryTermBudget:
    """Starts a regional glossary term budget in status planned."""
    return RegionalGlossaryTermBudget(
        code=code,
        title=title,
        freshness_hours=0,
        visible=False,
        priority=0,
        column="",
        budget=0.0,
        country="",
        accuracy=0.0,
        notes="",
        approved=False,
        status=RegionalGlossaryTermBudgetStatus.PLANNED,
    )


class RegionalGlossaryTermBudgetStore(Protocol):
    """Keeps regional glossary term budgets by code."""

    def find(self, code: str) -> RegionalGlossaryTermBudget | None: ...

    def save(self, item: RegionalGlossaryTermBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalGlossaryTermBudget]: ...


@dataclass
class MemoryRegionalGlossaryTermBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalGlossaryTermBudget]
    order: list[str]

    def find(self, code: str) -> RegionalGlossaryTermBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalGlossaryTermBudget) -> None:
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

    def list(self) -> list[RegionalGlossaryTermBudget]:
        out: list[RegionalGlossaryTermBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_glossary_term_budget_store() -> RegionalGlossaryTermBudgetStore:
    return MemoryRegionalGlossaryTermBudgetStore(items={}, order=[])


@dataclass
class CachedRegionalGlossaryTermBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalGlossaryTermBudgetStore
    entries: dict[str, RegionalGlossaryTermBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalGlossaryTermBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalGlossaryTermBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalGlossaryTermBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalGlossaryTermBudget]:
        return self.inner.list()


def new_cached_regional_glossary_term_budget_store(
    inner: MemoryRegionalGlossaryTermBudgetStore,
    ttl: int,
    clock: Clock,
) -> RegionalGlossaryTermBudgetStore:
    return CachedRegionalGlossaryTermBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalGlossaryTermBudgetQuery:
    """Selects regional glossary term budgets. Empty fields match all."""

    country: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalGlossaryTermBudget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalGlossaryTermBudget]) -> list[RegionalGlossaryTermBudget]:
        matched: list[RegionalGlossaryTermBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_glossary_term_budgets(
    store: RegionalGlossaryTermBudgetStore,
    query: RegionalGlossaryTermBudgetQuery,
) -> list[RegionalGlossaryTermBudget]:
    return query.apply(store.list())


class RegionalGlossaryTermBudgetModifier(Protocol):
    """One step of the regional glossary term budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGlossaryTermBudget, value: float) -> float: ...


@dataclass
class CapRegionalGlossaryTermBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalGlossaryTermBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalGlossaryTermBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalGlossaryTermBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalGlossaryTermBudgetPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: RegionalGlossaryTermBudget, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class RegionalGlossaryTermBudgetEngine:
    """Runs the regional glossary term budget steps in order and keeps a trace of each."""

    steps: list[RegionalGlossaryTermBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalGlossaryTermBudget) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[RegionalGlossaryTermBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_glossary_term_budget_engine() -> RegionalGlossaryTermBudgetEngine:
    return RegionalGlossaryTermBudgetEngine(
        steps=[CapRegionalGlossaryTermBudgetAdjuster(cap=36017.0), MinimumRegionalGlossaryTermBudgetAdjuster(minimum=20.0), RegionalGlossaryTermBudgetPriorityOffsetAdjuster(weight=1.32)],
        trace=[],
        floor=4.2,
        ceiling=39502.9,
    )


@dataclass
class RegionalGlossaryTermBudgetReport:
    """Totals of regional glossary term budgets by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_regional_glossary_term_budget_report(
    title: str,
    items: list[RegionalGlossaryTermBudget],
    clock: Clock,
) -> RegionalGlossaryTermBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalGlossaryTermBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_glossary_term_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_glossary_term_budget_code(code: str) -> str:
    """Puts a regional glossary term budget code in its canonical RGTB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RGTB-"):
        return clean
    return f"RGTB-{clean.replace(' ', '-')}"


def regional_glossary_term_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_glossary_term_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23327.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23327.0:
            break
        spent += amount
        accepted += 1
    return accepted
