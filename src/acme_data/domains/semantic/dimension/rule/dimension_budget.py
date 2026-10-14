"""Dimension budgets: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.draft.tiered_query_plan_policy import (
    TieredQueryPlanPolicy,
    tiered_query_plan_policy_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class DimensionBudgetStatus(StrEnum):
    """Where a dimension budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionBudget:
    """A dimension budget as the dimension team keeps it."""

    code: str
    name: str
    margin: float
    grace_days: int
    pinned: bool
    phone: str
    starts_at: int
    partition: str
    watermark: int
    attributes: dict[str, str]
    accuracy: float
    status: DimensionBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionBudgetStatus) -> bool:
        match self.status:
            case DimensionBudgetStatus.REQUESTED:
                return next_ == DimensionBudgetStatus.GRANTED or next_ == DimensionBudgetStatus.EXPIRED
            case DimensionBudgetStatus.GRANTED:
                return next_ == DimensionBudgetStatus.REVOKED
            case DimensionBudgetStatus.REVOKED:
                match next_:
                    case DimensionBudgetStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.grace_days) - float(self.starts_at), 2)

    def copy(self) -> DimensionBudget:
        return DimensionBudget(
            code=self.code,
            name=self.name,
            margin=self.margin,
            grace_days=self.grace_days,
            pinned=self.pinned,
            phone=self.phone,
            starts_at=self.starts_at,
            partition=self.partition,
            watermark=self.watermark,
            attributes=self.attributes,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_budget(code: str, name: str) -> DimensionBudget:
    """Starts a dimension budget in status requested."""
    return DimensionBudget(
        code=code,
        name=name,
        margin=0.0,
        grace_days=0,
        pinned=False,
        phone="",
        starts_at=0,
        partition="",
        watermark=0,
        attributes={},
        accuracy=0.0,
        status=DimensionBudgetStatus.REQUESTED,
    )


class DimensionBudgetRule(Protocol):
    """A rule a dimension budget must pass. Check returns its problems, or none."""

    def check(self, item: DimensionBudget) -> list[str]: ...


@dataclass
class DimensionBudgetGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DimensionBudget) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionBudgetRequiredCodeRule:
    message: str

    def check(self, item: DimensionBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionBudgetCodeLengthRule:
    max_length: int

    def check(self, item: DimensionBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionBudgetRequiredPartitionRule:
    message: str

    def check(self, item: DimensionBudget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionBudgetCodePrefixRule:
    prefix: str

    def check(self, item: DimensionBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionBudgetValidator:
    """Runs every rule of a dimension budget."""

    rules: list[DimensionBudgetRule]

    def validate(self, item: DimensionBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_budget_validator() -> DimensionBudgetValidator:
    return DimensionBudgetValidator(
        rules=[DimensionBudgetGraceDaysRangeRule(min=16, max=86400), DimensionBudgetRequiredCodeRule(message="dimension budget needs a value"), DimensionBudgetCodeLengthRule(max_length=86400), DimensionBudgetRequiredPartitionRule(message="dimension budget needs this field"), DimensionBudgetCodePrefixRule(prefix="OPS")],
    )


class DimensionBudgetStore(Protocol):
    """Keeps dimension budgets by code."""

    def find(self, code: str) -> DimensionBudget | None: ...

    def save(self, item: DimensionBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionBudget]: ...


@dataclass
class MemoryDimensionBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionBudget]
    order: list[str]

    def find(self, code: str) -> DimensionBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionBudget) -> None:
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

    def list(self) -> list[DimensionBudget]:
        out: list[DimensionBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_budget_store() -> DimensionBudgetStore:
    return MemoryDimensionBudgetStore(items={}, order=[])


@dataclass
class CachedDimensionBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionBudgetStore
    entries: dict[str, DimensionBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionBudget]:
        return self.inner.list()


def new_cached_dimension_budget_store(
    inner: MemoryDimensionBudgetStore,
    ttl: int,
    clock: Clock,
) -> DimensionBudgetStore:
    return CachedDimensionBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionBudgetQuery:
    """Selects dimension budgets. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionBudget]) -> list[DimensionBudget]:
        matched: list[DimensionBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_budgets(store: DimensionBudgetStore, query: DimensionBudgetQuery) -> list[DimensionBudget]:
    return query.apply(store.list())


@dataclass
class DimensionBudgetView:
    """How screens and exports show a dimension budget."""

    code: str
    name: str
    margin: str
    grace_days_text: str
    pinned_text: str
    phone: str
    starts_at: str
    partition: str
    watermark: str
    accuracy: str
    status_label: str


def to_dimension_budget_view(item: DimensionBudget) -> DimensionBudgetView:
    return DimensionBudgetView(
        code=truncate(item.code, 80),
        name=item.name,
        margin=format(item.margin, ".2f"),
        grace_days_text=str(item.grace_days),
        pinned_text=f"{item.pinned}",
        phone=item.phone,
        starts_at=str(item.starts_at),
        partition=item.partition,
        watermark=str(item.watermark),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_budget_views(items: list[DimensionBudget]) -> list[DimensionBudgetView]:
    views: list[DimensionBudgetView] = []
    for item in items:
        views.append(to_dimension_budget_view(item))
    return views


def sum_dimension_budget_view(view: DimensionBudgetView) -> float:
    parsed_margin = float(view.margin)
    parsed_grace_days = int(view.grace_days_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_margin + float(parsed_grace_days) + float(parsed_starts_at)


def dimension_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_dimension_budget_code(code: str) -> str:
    """Puts a dimension budget code in its canonical DB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DB-"):
        return clean
    return f"DB-{clean.replace(' ', '-')}"


def summarize_tiered_query_plan_policies_for_budget(items: list[TieredQueryPlanPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_dimension_budgets_from_policy(items: list[TieredQueryPlanPolicy]) -> list[DimensionBudget]:
    out: list[DimensionBudget] = []
    for item in items:
        derived = new_dimension_budget(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_dimension_budget(item: DimensionBudget) -> float:
    return tiered_query_plan_policy_weight(6, True)
