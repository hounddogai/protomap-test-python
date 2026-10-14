"""Global budget items: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.default_credit_audit.capped_warehouse_credit_milestone import (
    capped_warehouse_credit_milestone_bucket,
)
from acme_data.domains.costops.warehouse_credit.default_credit_audit.primary_warehouse_credit_record import (
    PrimaryWarehouseCreditRecord,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class GlobalBudgetItemStatus(StrEnum):
    """Where a global budget item is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalBudgetItem:
    """One global budget item, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    ends_at: int
    batch_size: int
    budget: float
    column: str
    status: GlobalBudgetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBudgetItemStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalBudgetItemStatus) -> bool:
        match self.status:
            case GlobalBudgetItemStatus.OPEN:
                match next_:
                    case GlobalBudgetItemStatus.REOPENED:
                        return True
                return False
            case GlobalBudgetItemStatus.IN_REVIEW:
                return next_ == GlobalBudgetItemStatus.RESOLVED or next_ == GlobalBudgetItemStatus.ARCHIVED
            case GlobalBudgetItemStatus.RESOLVED:
                match next_:
                    case GlobalBudgetItemStatus.ARCHIVED:
                        return True
                return False
            case GlobalBudgetItemStatus.REOPENED:
                return next_ == GlobalBudgetItemStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalBudgetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global budget item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(self.budget - float(self.ends_at), 2)

    def copy(self) -> GlobalBudgetItem:
        return GlobalBudgetItem(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            batch_size=self.batch_size,
            budget=self.budget,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_budget_item(code: str, title: str) -> GlobalBudgetItem:
    """Starts a global budget item in status open."""
    return GlobalBudgetItem(
        code=code,
        title=title,
        reviewer="",
        ends_at=0,
        batch_size=0,
        budget=0.0,
        column="",
        status=GlobalBudgetItemStatus.OPEN,
    )


class GlobalBudgetItemRule(Protocol):
    """A rule a global budget item must pass. Check returns its problems, or none."""

    def check(self, item: GlobalBudgetItem) -> list[str]: ...


@dataclass
class GlobalBudgetItemAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GlobalBudgetItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class GlobalBudgetItemColumnLengthRule:
    max_length: int

    def check(self, item: GlobalBudgetItem) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBudgetItemCodeLengthRule:
    max_length: int

    def check(self, item: GlobalBudgetItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBudgetItemValidator:
    """Runs every rule of a global budget item."""

    rules: list[GlobalBudgetItemRule]

    def validate(self, item: GlobalBudgetItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalBudgetItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalBudgetItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_budget_item_validator() -> GlobalBudgetItemValidator:
    return GlobalBudgetItemValidator(
        rules=[GlobalBudgetItemAllowedTitleRule(allowed=[]), GlobalBudgetItemColumnLengthRule(max_length=80), GlobalBudgetItemCodeLengthRule(max_length=32)],
    )


class GlobalBudgetItemStore(Protocol):
    """Keeps global budget items by code."""

    def find(self, code: str) -> GlobalBudgetItem | None: ...

    def save(self, item: GlobalBudgetItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBudgetItem]: ...


@dataclass
class MemoryGlobalBudgetItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBudgetItem]
    order: list[str]

    def find(self, code: str) -> GlobalBudgetItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBudgetItem) -> None:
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

    def list(self) -> list[GlobalBudgetItem]:
        out: list[GlobalBudgetItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_budget_item_store() -> GlobalBudgetItemStore:
    return MemoryGlobalBudgetItemStore(items={}, order=[])


@dataclass
class CachedGlobalBudgetItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBudgetItemStore
    entries: dict[str, GlobalBudgetItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBudgetItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBudgetItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBudgetItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBudgetItem]:
        return self.inner.list()


def new_cached_global_budget_item_store(
    inner: MemoryGlobalBudgetItemStore,
    ttl: int,
    clock: Clock,
) -> GlobalBudgetItemStore:
    return CachedGlobalBudgetItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalBudgetItemQuery:
    """Selects global budget items. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBudgetItem) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBudgetItem]) -> list[GlobalBudgetItem]:
        matched: list[GlobalBudgetItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_budget_items(store: GlobalBudgetItemStore, query: GlobalBudgetItemQuery) -> list[GlobalBudgetItem]:
    return query.apply(store.list())


class GlobalBudgetItemStep(Protocol):
    """One step of the global budget item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalBudgetItem, value: float) -> float: ...


@dataclass
class TitleGlobalBudgetItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalBudgetItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalBudgetItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalBudgetItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalBudgetItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalBudgetItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalBudgetItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalBudgetItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalBudgetItemEngine:
    """Runs the global budget item steps in order and keeps a trace of each."""

    steps: list[GlobalBudgetItemStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalBudgetItem) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[GlobalBudgetItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_budget_item_engine() -> GlobalBudgetItemEngine:
    return GlobalBudgetItemEngine(
        steps=[TitleGlobalBudgetItemAdjuster(factors={"central": 0.8, "online": 0.96, "north": 1.23}), TieredGlobalBudgetItemAdjuster(bounds=[2273.0, 9550.0], rates=[0.82, 0.95]), MinimumGlobalBudgetItemAdjuster(minimum=21.4), PercentGlobalBudgetItemAdjuster(percent=-5.1)],
        trace=[],
        floor=4.7,
        ceiling=37654.8,
    )


@dataclass
class GlobalBudgetItemDesk:
    """Moves global budget items through their life cycle and keeps a journal of what it did."""

    store: GlobalBudgetItemStore
    validator: GlobalBudgetItemValidator
    clock: Clock
    journal: list[str]
    engine: GlobalBudgetItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global budget item {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalBudgetItemStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global budget item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalBudgetItemStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global budget item {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_budget_item_desk(store: GlobalBudgetItemStore, clock: Clock) -> GlobalBudgetItemDesk:
    return GlobalBudgetItemDesk(
        store=store,
        validator=default_global_budget_item_validator(),
        clock=clock,
        journal=[],
        engine=default_global_budget_item_engine(),
    )


def global_budget_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def global_budget_item_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def global_budget_item_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_budget_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_warehouse_credit_records_for_item(
    items: list[PrimaryWarehouseCreditRecord],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_global_budget_items_from_record(items: list[PrimaryWarehouseCreditRecord]) -> list[GlobalBudgetItem]:
    out: list[GlobalBudgetItem] = []
    for item in items:
        derived = new_global_budget_item(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_global_budget_item(item: GlobalBudgetItem) -> str:
    return capped_warehouse_credit_milestone_bucket(item.effective_exposure())
