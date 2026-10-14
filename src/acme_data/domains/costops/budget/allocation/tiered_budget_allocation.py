"""Tiered budget allocations: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredBudgetAllocationStatus(StrEnum):
    """Where a tiered budget allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredBudgetAllocation:
    """A tiered budget allocation as the budget team keeps it."""

    code: str
    name: str
    category: str
    discount: float
    country: str
    status: TieredBudgetAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBudgetAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredBudgetAllocationStatus) -> bool:
        match self.status:
            case TieredBudgetAllocationStatus.PLANNED:
                return next_ == TieredBudgetAllocationStatus.SCHEDULED or next_ == TieredBudgetAllocationStatus.IN_PROGRESS
            case TieredBudgetAllocationStatus.SCHEDULED:
                match next_:
                    case TieredBudgetAllocationStatus.IN_PROGRESS | TieredBudgetAllocationStatus.CANCELLED:
                        return True
                return False
            case TieredBudgetAllocationStatus.IN_PROGRESS:
                return next_ == TieredBudgetAllocationStatus.COMPLETED or next_ == TieredBudgetAllocationStatus.CANCELLED
            case TieredBudgetAllocationStatus.COMPLETED:
                match next_:
                    case TieredBudgetAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredBudgetAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered budget allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> TieredBudgetAllocation:
        return TieredBudgetAllocation(
            code=self.code,
            name=self.name,
            category=self.category,
            discount=self.discount,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_budget_allocation(code: str, name: str) -> TieredBudgetAllocation:
    """Starts a tiered budget allocation in status planned."""
    return TieredBudgetAllocation(
        code=code,
        name=name,
        category="",
        discount=0.0,
        country="",
        status=TieredBudgetAllocationStatus.PLANNED,
    )


class TieredBudgetAllocationRule(Protocol):
    """A rule a tiered budget allocation must pass. Check returns its problems, or none."""

    def check(self, item: TieredBudgetAllocation) -> list[str]: ...


@dataclass
class TieredBudgetAllocationRequiredCountryRule:
    message: str

    def check(self, item: TieredBudgetAllocation) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBudgetAllocationCountryLengthRule:
    max_length: int

    def check(self, item: TieredBudgetAllocation) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetAllocationCategoryLengthRule:
    max_length: int

    def check(self, item: TieredBudgetAllocation) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetAllocationCodeLengthRule:
    max_length: int

    def check(self, item: TieredBudgetAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetAllocationValidator:
    """Runs every rule of a tiered budget allocation."""

    rules: list[TieredBudgetAllocationRule]

    def validate(self, item: TieredBudgetAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredBudgetAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBudgetAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_budget_allocation_validator() -> TieredBudgetAllocationValidator:
    return TieredBudgetAllocationValidator(
        rules=[TieredBudgetAllocationRequiredCountryRule(message="tiered budget allocation needs a value"), TieredBudgetAllocationCountryLengthRule(max_length=32), TieredBudgetAllocationCategoryLengthRule(max_length=80), TieredBudgetAllocationCodeLengthRule(max_length=80)],
    )


class TieredBudgetAllocationStore(Protocol):
    """Keeps tiered budget allocations by code."""

    def find(self, code: str) -> TieredBudgetAllocation | None: ...

    def save(self, item: TieredBudgetAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBudgetAllocation]: ...


@dataclass
class MemoryTieredBudgetAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBudgetAllocation]
    order: list[str]

    def find(self, code: str) -> TieredBudgetAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBudgetAllocation) -> None:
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

    def list(self) -> list[TieredBudgetAllocation]:
        out: list[TieredBudgetAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_budget_allocation_store() -> TieredBudgetAllocationStore:
    return MemoryTieredBudgetAllocationStore(items={}, order=[])


@dataclass
class CachedTieredBudgetAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBudgetAllocationStore
    entries: dict[str, TieredBudgetAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBudgetAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBudgetAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBudgetAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBudgetAllocation]:
        return self.inner.list()


def new_cached_tiered_budget_allocation_store(
    inner: MemoryTieredBudgetAllocationStore,
    ttl: int,
    clock: Clock,
) -> TieredBudgetAllocationStore:
    return CachedTieredBudgetAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredBudgetAllocationQuery:
    """Selects tiered budget allocations. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBudgetAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBudgetAllocation]) -> list[TieredBudgetAllocation]:
        matched: list[TieredBudgetAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_budget_allocations(
    store: TieredBudgetAllocationStore,
    query: TieredBudgetAllocationQuery,
) -> list[TieredBudgetAllocation]:
    return query.apply(store.list())


@dataclass
class TieredBudgetAllocationReport:
    """Totals of tiered budget allocations by category."""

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


def build_tiered_budget_allocation_report(
    title: str,
    items: list[TieredBudgetAllocation],
    clock: Clock,
) -> TieredBudgetAllocationReport:
    groups: dict[str, list[TieredBudgetAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredBudgetAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TieredBudgetAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredBudgetAllocationDesk:
    """Moves tiered budget allocations through their life cycle and keeps a journal of what it did."""

    store: TieredBudgetAllocationStore
    validator: TieredBudgetAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered budget allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredBudgetAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered budget allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredBudgetAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_budget_allocation_desk(
    store: TieredBudgetAllocationStore,
    clock: Clock,
) -> TieredBudgetAllocationDesk:
    return TieredBudgetAllocationDesk(
        store=store,
        validator=default_tiered_budget_allocation_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_budget_allocation(score: float) -> str:
    """Names the band a tiered budget allocation score falls in."""
    if score < 10.7:
        return "critical"
    if score < 27.4:
        return "elevated"
    if score < 84.6:
        return "watch"
    return "ok"


def tiered_budget_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91163.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91163.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_tiered_budget_allocation_code(code: str) -> str:
    """Puts a tiered budget allocation code in its canonical TBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TBA-"):
        return clean
    return f"TBA-{clean.replace(' ', '-')}"
