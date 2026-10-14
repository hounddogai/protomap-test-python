"""Cell run budgets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CellRunBudgetStatus(StrEnum):
    """Where a cell run budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CellRunBudget:
    """A cell run budget. Its code is unique within a tenant."""

    code: str
    name: str
    sequence: int
    expires_at: int
    budget: float
    version: int
    score: float
    floor_value: float
    status: CellRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CellRunBudgetStatus) -> bool:
        match self.status:
            case CellRunBudgetStatus.DRAFT:
                match next_:
                    case CellRunBudgetStatus.PENDING | CellRunBudgetStatus.ACTIVE:
                        return True
                return False
            case CellRunBudgetStatus.PENDING:
                return next_ == CellRunBudgetStatus.CLOSED
            case CellRunBudgetStatus.ACTIVE:
                match next_:
                    case CellRunBudgetStatus.SUSPENDED:
                        return True
                return False
            case CellRunBudgetStatus.SUSPENDED:
                return next_ == CellRunBudgetStatus.CLOSED
        return False

    def move_to(self, next_: CellRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_total(self) -> float:
        return round(self.score - float(self.sequence), 2)

    def copy(self) -> CellRunBudget:
        return CellRunBudget(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            expires_at=self.expires_at,
            budget=self.budget,
            version=self.version,
            score=self.score,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_budget(code: str, name: str) -> CellRunBudget:
    """Starts a cell run budget in status draft."""
    return CellRunBudget(
        code=code,
        name=name,
        sequence=0,
        expires_at=0,
        budget=0.0,
        version=0,
        score=0.0,
        floor_value=0.0,
        status=CellRunBudgetStatus.DRAFT,
    )


class CellRunBudgetRule(Protocol):
    """A rule a cell run budget must pass. Check returns its problems, or none."""

    def check(self, item: CellRunBudget) -> list[str]: ...


@dataclass
class CellRunBudgetCodeLengthRule:
    max_length: int

    def check(self, item: CellRunBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CellRunBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class CellRunBudgetRequiredCodeRule:
    message: str

    def check(self, item: CellRunBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunBudgetExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CellRunBudget) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunBudgetVersionRangeRule:
    min: int
    max: int

    def check(self, item: CellRunBudget) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CellRunBudgetRequiredNameRule:
    message: str

    def check(self, item: CellRunBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunBudgetValidator:
    """Runs every rule of a cell run budget."""

    rules: list[CellRunBudgetRule]

    def validate(self, item: CellRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_budget_validator() -> CellRunBudgetValidator:
    return CellRunBudgetValidator(
        rules=[CellRunBudgetCodeLengthRule(max_length=255), CellRunBudgetAllowedCodeRule(allowed=["default"]), CellRunBudgetRequiredCodeRule(message="cell run budget needs a value"), CellRunBudgetExpiresAtRangeRule(min=120, max=1000), CellRunBudgetVersionRangeRule(min=1000, max=3600), CellRunBudgetRequiredNameRule(message="cell run budget needs this field")],
    )


class CellRunBudgetStore(Protocol):
    """Keeps cell run budgets by code."""

    def find(self, code: str) -> CellRunBudget | None: ...

    def save(self, item: CellRunBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunBudget]: ...


@dataclass
class MemoryCellRunBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunBudget]
    order: list[str]

    def find(self, code: str) -> CellRunBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunBudget) -> None:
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

    def list(self) -> list[CellRunBudget]:
        out: list[CellRunBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_budget_store() -> CellRunBudgetStore:
    return MemoryCellRunBudgetStore(items={}, order=[])


@dataclass
class CachedCellRunBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunBudgetStore
    entries: dict[str, CellRunBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunBudget]:
        return self.inner.list()


def new_cached_cell_run_budget_store(inner: MemoryCellRunBudgetStore, ttl: int, clock: Clock) -> CellRunBudgetStore:
    return CachedCellRunBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunBudgetQuery:
    """Selects cell run budgets. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunBudget]) -> list[CellRunBudget]:
        matched: list[CellRunBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_budgets(store: CellRunBudgetStore, query: CellRunBudgetQuery) -> list[CellRunBudget]:
    return query.apply(store.list())


@dataclass
class CellRunBudgetWorkflow:
    """Moves cell run budgets through their life cycle and keeps a journal of what it did."""

    store: CellRunBudgetStore
    validator: CellRunBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunBudgetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cell_run_budget_workflow(store: CellRunBudgetStore, clock: Clock) -> CellRunBudgetWorkflow:
    return CellRunBudgetWorkflow(
        store=store,
        validator=default_cell_run_budget_validator(),
        clock=clock,
        journal=[],
    )


def merge_cell_run_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_cell_run_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def cell_run_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_cell_run_budget(score: float) -> str:
    """Names the band a cell run budget score falls in."""
    if score < 13.9:
        return "minimal"
    if score < 31.5:
        return "high"
    return "watch"
