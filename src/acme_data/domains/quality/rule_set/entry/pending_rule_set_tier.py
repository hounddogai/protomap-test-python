"""Pending rule set tiers: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.profile_schedule.pending_profile_assignment import (
    PendingProfileAssignment,
    pending_profile_assignment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingRuleSetTierStatus(StrEnum):
    """Where a pending rule set tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingRuleSetTier:
    """A pending rule set tier as the rule set team keeps it."""

    code: str
    name: str
    description: str
    rate: float
    dataset_id: str
    row_count: int
    unit: str
    quantity: int
    margin: float
    priority: int
    ceiling: float
    status: PendingRuleSetTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRuleSetTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingRuleSetTierStatus) -> bool:
        match self.status:
            case PendingRuleSetTierStatus.PLANNED:
                return next_ == PendingRuleSetTierStatus.IN_PROGRESS
            case PendingRuleSetTierStatus.SCHEDULED:
                match next_:
                    case PendingRuleSetTierStatus.IN_PROGRESS:
                        return True
                return False
            case PendingRuleSetTierStatus.IN_PROGRESS:
                match next_:
                    case PendingRuleSetTierStatus.COMPLETED | PendingRuleSetTierStatus.CANCELLED:
                        return True
                return False
            case PendingRuleSetTierStatus.COMPLETED:
                match next_:
                    case PendingRuleSetTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingRuleSetTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending rule set tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_total(self) -> float:
        return round(self.ceiling * float(self.priority), 2)

    def copy(self) -> PendingRuleSetTier:
        return PendingRuleSetTier(
            code=self.code,
            name=self.name,
            description=self.description,
            rate=self.rate,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            unit=self.unit,
            quantity=self.quantity,
            margin=self.margin,
            priority=self.priority,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_rule_set_tier(code: str, name: str) -> PendingRuleSetTier:
    """Starts a pending rule set tier in status planned."""
    return PendingRuleSetTier(
        code=code,
        name=name,
        description="",
        rate=0.0,
        dataset_id="",
        row_count=0,
        unit="",
        quantity=0,
        margin=0.0,
        priority=0,
        ceiling=0.0,
        status=PendingRuleSetTierStatus.PLANNED,
    )


class PendingRuleSetTierRule(Protocol):
    """A rule a pending rule set tier must pass. Check returns its problems, or none."""

    def check(self, item: PendingRuleSetTier) -> list[str]: ...


@dataclass
class PendingRuleSetTierQuantityRangeRule:
    min: int
    max: int

    def check(self, item: PendingRuleSetTier) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingRuleSetTierRequiredCodeRule:
    message: str

    def check(self, item: PendingRuleSetTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRuleSetTierMarginRangeRule:
    min: float
    max: float

    def check(self, item: PendingRuleSetTier) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingRuleSetTierDatasetIdLengthRule:
    max_length: int

    def check(self, item: PendingRuleSetTier) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRuleSetTierCodeLengthRule:
    max_length: int

    def check(self, item: PendingRuleSetTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRuleSetTierValidator:
    """Runs every rule of a pending rule set tier."""

    rules: list[PendingRuleSetTierRule]

    def validate(self, item: PendingRuleSetTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingRuleSetTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRuleSetTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_rule_set_tier_validator() -> PendingRuleSetTierValidator:
    return PendingRuleSetTierValidator(
        rules=[PendingRuleSetTierQuantityRangeRule(min=16, max=64), PendingRuleSetTierRequiredCodeRule(message="pending rule set tier needs this field"), PendingRuleSetTierMarginRangeRule(min=9.7, max=4724.4), PendingRuleSetTierDatasetIdLengthRule(max_length=255), PendingRuleSetTierCodeLengthRule(max_length=86400)],
    )


class PendingRuleSetTierStore(Protocol):
    """Keeps pending rule set tiers by code."""

    def find(self, code: str) -> PendingRuleSetTier | None: ...

    def save(self, item: PendingRuleSetTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingRuleSetTier]: ...


@dataclass
class MemoryPendingRuleSetTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingRuleSetTier]
    order: list[str]

    def find(self, code: str) -> PendingRuleSetTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingRuleSetTier) -> None:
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

    def list(self) -> list[PendingRuleSetTier]:
        out: list[PendingRuleSetTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_rule_set_tier_store() -> PendingRuleSetTierStore:
    return MemoryPendingRuleSetTierStore(items={}, order=[])


@dataclass
class CachedPendingRuleSetTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingRuleSetTierStore
    entries: dict[str, PendingRuleSetTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingRuleSetTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingRuleSetTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingRuleSetTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingRuleSetTier]:
        return self.inner.list()


def new_cached_pending_rule_set_tier_store(
    inner: MemoryPendingRuleSetTierStore,
    ttl: int,
    clock: Clock,
) -> PendingRuleSetTierStore:
    return CachedPendingRuleSetTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingRuleSetTierQuery:
    """Selects pending rule set tiers. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingRuleSetTier) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingRuleSetTier]) -> list[PendingRuleSetTier]:
        matched: list[PendingRuleSetTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_rule_set_tiers(
    store: PendingRuleSetTierStore,
    query: PendingRuleSetTierQuery,
) -> list[PendingRuleSetTier]:
    return query.apply(store.list())


@dataclass
class PendingRuleSetTierReport:
    """Totals of pending rule set tiers by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_pending_rule_set_tier_report(
    title: str,
    items: list[PendingRuleSetTier],
    clock: Clock,
) -> PendingRuleSetTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingRuleSetTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingRuleSetTierWorkflow:
    """Moves pending rule set tiers through their life cycle and keeps a journal of what it did."""

    store: PendingRuleSetTierStore
    validator: PendingRuleSetTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rule set tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingRuleSetTierStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rule set tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingRuleSetTierStatus.CANCELLED)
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


def new_pending_rule_set_tier_workflow(store: PendingRuleSetTierStore, clock: Clock) -> PendingRuleSetTierWorkflow:
    return PendingRuleSetTierWorkflow(
        store=store,
        validator=default_pending_rule_set_tier_validator(),
        clock=clock,
        journal=[],
    )


def pending_rule_set_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_pending_rule_set_tier_code(code: str) -> str:
    """Puts a pending rule set tier code in its canonical PRST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRST-"):
        return clean
    return f"PRST-{clean.replace(' ', '-')}"


def summarize_pending_profile_assignments_for_tier(items: list[PendingProfileAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_pending_rule_set_tiers_from_assignment(
    items: list[PendingProfileAssignment],
) -> list[PendingRuleSetTier]:
    out: list[PendingRuleSetTier] = []
    for item in items:
        derived = new_pending_rule_set_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_pending_rule_set_tier(item: PendingRuleSetTier) -> float:
    return pending_profile_assignment_weight(6, True)
