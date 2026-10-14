"""Variant cycles: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class VariantCycleStatus(StrEnum):
    """Where a variant cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class VariantCycle:
    """One variant cycle, with what the planners need to act on it."""

    code: str
    label: str
    currency: str
    budget: float
    discount: float
    status: VariantCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: VariantCycleStatus) -> bool:
        match self.status:
            case VariantCycleStatus.PLANNED:
                return next_ == VariantCycleStatus.IN_PROGRESS
            case VariantCycleStatus.SCHEDULED:
                return next_ == VariantCycleStatus.IN_PROGRESS
            case VariantCycleStatus.IN_PROGRESS:
                return next_ == VariantCycleStatus.COMPLETED
            case VariantCycleStatus.COMPLETED:
                return next_ == VariantCycleStatus.CANCELLED
        return False

    def move_to(self, next_: VariantCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'variant cycle'} {self.code}"

    def effective_value(self) -> float:
        return round(self.discount + self.budget, 2)

    def copy(self) -> VariantCycle:
        return VariantCycle(
            code=self.code,
            label=self.label,
            currency=self.currency,
            budget=self.budget,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_cycle(code: str, label: str) -> VariantCycle:
    """Starts a variant cycle in status planned."""
    return VariantCycle(
        code=code,
        label=label,
        currency="",
        budget=0.0,
        discount=0.0,
        status=VariantCycleStatus.PLANNED,
    )


class VariantCycleRule(Protocol):
    """A rule a variant cycle must pass. Check returns its problems, or none."""

    def check(self, item: VariantCycle) -> list[str]: ...


@dataclass
class VariantCycleRequiredCodeRule:
    message: str

    def check(self, item: VariantCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantCycleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: VariantCycle) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class VariantCycleRequiredLabelRule:
    message: str

    def check(self, item: VariantCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantCycleRequiredCurrencyRule:
    message: str

    def check(self, item: VariantCycle) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantCycleValidator:
    """Runs every rule of a variant cycle."""

    rules: list[VariantCycleRule]

    def validate(self, item: VariantCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_cycle_validator() -> VariantCycleValidator:
    return VariantCycleValidator(
        rules=[VariantCycleRequiredCodeRule(message="variant cycle needs this field"), VariantCycleBudgetRangeRule(min=1.4, max=861.8), VariantCycleRequiredLabelRule(message="variant cycle needs an entry"), VariantCycleRequiredCurrencyRule(message="variant cycle needs this field")],
    )


class VariantCycleStore(Protocol):
    """Keeps variant cycles by code."""

    def find(self, code: str) -> VariantCycle | None: ...

    def save(self, item: VariantCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantCycle]: ...


@dataclass
class MemoryVariantCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantCycle]
    order: list[str]

    def find(self, code: str) -> VariantCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantCycle) -> None:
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

    def list(self) -> list[VariantCycle]:
        out: list[VariantCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_cycle_store() -> VariantCycleStore:
    return MemoryVariantCycleStore(items={}, order=[])


@dataclass
class CachedVariantCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantCycleStore
    entries: dict[str, VariantCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantCycle]:
        return self.inner.list()


def new_cached_variant_cycle_store(inner: MemoryVariantCycleStore, ttl: int, clock: Clock) -> VariantCycleStore:
    return CachedVariantCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantCycleQuery:
    """Selects variant cycles. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantCycle]) -> list[VariantCycle]:
        matched: list[VariantCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_cycles(store: VariantCycleStore, query: VariantCycleQuery) -> list[VariantCycle]:
    return query.apply(store.list())


@dataclass
class VariantCycleView:
    """How screens and exports show a variant cycle."""

    code_text: str
    label: str
    currency: str
    budget_text: str
    discount_text: str
    status_label: str


def to_variant_cycle_view(item: VariantCycle) -> VariantCycleView:
    return VariantCycleView(
        code_text=truncate(item.code, 120),
        label=item.label,
        currency=truncate(item.currency, 120),
        budget_text=format(item.budget, ".2f"),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_variant_cycle_views(items: list[VariantCycle]) -> list[VariantCycleView]:
    views: list[VariantCycleView] = []
    for item in items:
        views.append(to_variant_cycle_view(item))
    return views


def sum_variant_cycle_view(view: VariantCycleView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_discount = float(view.discount_text)
    return parsed_budget + parsed_discount


def variant_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def variant_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def variant_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_variant_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
