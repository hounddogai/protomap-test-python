"""Tiered view cycles: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.dimension_audit.dimension_policy import DimensionPolicy
from acme_data.domains.semantic.dimension.dimension_audit.dimension_threshold import dimension_threshold_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class TieredViewCycleStatus(StrEnum):
    """Where a tiered view cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredViewCycle:
    """The record of a tiered view cycle and its current status."""

    code: str
    label: str
    revision: int
    ceiling: float
    contact_email: str
    priority: int
    category: str
    amount: float
    budget: float
    partition: str
    weight: float
    status: TieredViewCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredViewCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredViewCycleStatus) -> bool:
        match self.status:
            case TieredViewCycleStatus.PROPOSED:
                return next_ == TieredViewCycleStatus.WITHDRAWN
            case TieredViewCycleStatus.APPROVED:
                return next_ == TieredViewCycleStatus.REJECTED or next_ == TieredViewCycleStatus.WITHDRAWN
            case TieredViewCycleStatus.REJECTED:
                return next_ == TieredViewCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredViewCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered view cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.priority) + self.amount, 2)

    def copy(self) -> TieredViewCycle:
        return TieredViewCycle(
            code=self.code,
            label=self.label,
            revision=self.revision,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            priority=self.priority,
            category=self.category,
            amount=self.amount,
            budget=self.budget,
            partition=self.partition,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_view_cycle(code: str, label: str) -> TieredViewCycle:
    """Starts a tiered view cycle in status proposed."""
    return TieredViewCycle(
        code=code,
        label=label,
        revision=0,
        ceiling=0.0,
        contact_email="",
        priority=0,
        category="",
        amount=0.0,
        budget=0.0,
        partition="",
        weight=0.0,
        status=TieredViewCycleStatus.PROPOSED,
    )


class TieredViewCycleRule(Protocol):
    """A rule a tiered view cycle must pass. Check returns its problems, or none."""

    def check(self, item: TieredViewCycle) -> list[str]: ...


@dataclass
class TieredViewCycleAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredViewCycle) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredViewCycleLabelLengthRule:
    max_length: int

    def check(self, item: TieredViewCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewCycleAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: TieredViewCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is out of range"]
        return []


@dataclass
class TieredViewCycleRequiredCategoryRule:
    message: str

    def check(self, item: TieredViewCycle) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredViewCycleContactEmailLengthRule:
    max_length: int

    def check(self, item: TieredViewCycle) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredViewCycleValidator:
    """Runs every rule of a tiered view cycle."""

    rules: list[TieredViewCycleRule]

    def validate(self, item: TieredViewCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredViewCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredViewCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_view_cycle_validator() -> TieredViewCycleValidator:
    return TieredViewCycleValidator(
        rules=[TieredViewCycleAmountRangeRule(min=4.0, max=4243.7), TieredViewCycleLabelLengthRule(max_length=255), TieredViewCycleAllowedCategoryRule(allowed=["global", "seasonal"]), TieredViewCycleRequiredCategoryRule(message="tiered view cycle needs an entry"), TieredViewCycleContactEmailLengthRule(max_length=16)],
    )


class TieredViewCycleStore(Protocol):
    """Keeps tiered view cycles by code."""

    def find(self, code: str) -> TieredViewCycle | None: ...

    def save(self, item: TieredViewCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredViewCycle]: ...


@dataclass
class MemoryTieredViewCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredViewCycle]
    order: list[str]

    def find(self, code: str) -> TieredViewCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredViewCycle) -> None:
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

    def list(self) -> list[TieredViewCycle]:
        out: list[TieredViewCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_view_cycle_store() -> TieredViewCycleStore:
    return MemoryTieredViewCycleStore(items={}, order=[])


@dataclass
class CachedTieredViewCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredViewCycleStore
    entries: dict[str, TieredViewCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredViewCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredViewCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredViewCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredViewCycle]:
        return self.inner.list()


def new_cached_tiered_view_cycle_store(
    inner: MemoryTieredViewCycleStore,
    ttl: int,
    clock: Clock,
) -> TieredViewCycleStore:
    return CachedTieredViewCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredViewCycleQuery:
    """Selects tiered view cycles. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredViewCycle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredViewCycle]) -> list[TieredViewCycle]:
        matched: list[TieredViewCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_view_cycles(store: TieredViewCycleStore, query: TieredViewCycleQuery) -> list[TieredViewCycle]:
    return query.apply(store.list())


@dataclass
class TieredViewCycleView:
    """How screens and exports show a tiered view cycle."""

    code: str
    label: str
    revision: str
    ceiling: str
    contact_email_text: str
    priority: str
    category: str
    amount_text: str
    budget: str
    partition_text: str
    weight_text: str
    status_label: str


def to_tiered_view_cycle_view(item: TieredViewCycle) -> TieredViewCycleView:
    return TieredViewCycleView(
        code=item.code,
        label=item.label,
        revision=str(item.revision),
        ceiling=format(item.ceiling, ".2f"),
        contact_email_text=item.contact_email,
        priority=str(item.priority),
        category=truncate(item.category, 64),
        amount_text=format(item.amount, ".2f"),
        budget=format(item.budget, ".2f"),
        partition_text=item.partition,
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_view_cycle_views(items: list[TieredViewCycle]) -> list[TieredViewCycleView]:
    views: list[TieredViewCycleView] = []
    for item in items:
        views.append(to_tiered_view_cycle_view(item))
    return views


def sum_tiered_view_cycle_view(view: TieredViewCycleView) -> float:
    parsed_revision = int(view.revision)
    parsed_ceiling = float(view.ceiling)
    parsed_priority = int(view.priority)
    return float(parsed_revision) + parsed_ceiling + float(parsed_priority)


@dataclass
class TieredViewCycleDesk:
    """Moves tiered view cycles through their life cycle and keeps a journal of what it did."""

    store: TieredViewCycleStore
    validator: TieredViewCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredViewCycleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered view cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredViewCycleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_tiered_view_cycle_desk(store: TieredViewCycleStore, clock: Clock) -> TieredViewCycleDesk:
    return TieredViewCycleDesk(
        store=store,
        validator=default_tiered_view_cycle_validator(),
        clock=clock,
        journal=[],
    )


def tiered_view_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_view_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def tiered_view_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_dimension_policies_for_cycle(items: list[DimensionPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_tiered_view_cycles_from_policy(items: list[DimensionPolicy]) -> list[TieredViewCycle]:
    out: list[TieredViewCycle] = []
    for item in items:
        derived = new_tiered_view_cycle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def split_tiered_view_cycle(item: TieredViewCycle) -> float:
    return dimension_threshold_weight(5, True)
