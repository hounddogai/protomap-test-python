"""Dimension milestones: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.preference.cache_entry_preference import CacheEntryPreference
from acme_data.domains.semantic.cache_entry.preference.capped_cache_entry_template import (
    capped_cache_entry_template_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionMilestoneStatus(StrEnum):
    """Where a dimension milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionMilestone:
    """The record of a dimension milestone and its current status."""

    code: str
    title: str
    grace_days: int
    label: str
    phone: str
    locale: str
    status: DimensionMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionMilestoneStatus) -> bool:
        match self.status:
            case DimensionMilestoneStatus.PLANNED:
                return next_ == DimensionMilestoneStatus.CANCELLED
            case DimensionMilestoneStatus.SCHEDULED:
                match next_:
                    case DimensionMilestoneStatus.COMPLETED | DimensionMilestoneStatus.CANCELLED:
                        return True
                return False
            case DimensionMilestoneStatus.IN_PROGRESS:
                match next_:
                    case DimensionMilestoneStatus.COMPLETED | DimensionMilestoneStatus.CANCELLED:
                        return True
                return False
            case DimensionMilestoneStatus.COMPLETED:
                return next_ == DimensionMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: DimensionMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'dimension milestone'} {self.code}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> DimensionMilestone:
        return DimensionMilestone(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            label=self.label,
            phone=self.phone,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_dimension_milestone(code: str, title: str) -> DimensionMilestone:
    """Starts a dimension milestone in status planned."""
    return DimensionMilestone(
        code=code,
        title=title,
        grace_days=0,
        label="",
        phone="",
        locale="",
        status=DimensionMilestoneStatus.PLANNED,
    )


class DimensionMilestoneRule(Protocol):
    """A rule a dimension milestone must pass. Check returns its problems, or none."""

    def check(self, item: DimensionMilestone) -> list[str]: ...


@dataclass
class DimensionMilestoneRequiredPhoneRule:
    message: str

    def check(self, item: DimensionMilestone) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DimensionMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class DimensionMilestoneRequiredLabelRule:
    message: str

    def check(self, item: DimensionMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: DimensionMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionMilestoneRequiredCodeRule:
    message: str

    def check(self, item: DimensionMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: DimensionMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionMilestoneValidator:
    """Runs every rule of a dimension milestone."""

    rules: list[DimensionMilestoneRule]

    def validate(self, item: DimensionMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_milestone_validator() -> DimensionMilestoneValidator:
    return DimensionMilestoneValidator(
        rules=[DimensionMilestoneRequiredPhoneRule(message="dimension milestone needs a value"), DimensionMilestoneAllowedCodeRule(allowed=[]), DimensionMilestoneRequiredLabelRule(message="dimension milestone needs this field"), DimensionMilestoneCodeLengthRule(max_length=86400), DimensionMilestoneRequiredCodeRule(message="dimension milestone needs this field"), DimensionMilestoneCodePrefixRule(prefix="Q")],
    )


class DimensionMilestoneStore(Protocol):
    """Keeps dimension milestones by code."""

    def find(self, code: str) -> DimensionMilestone | None: ...

    def save(self, item: DimensionMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionMilestone]: ...


@dataclass
class MemoryDimensionMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionMilestone]
    order: list[str]

    def find(self, code: str) -> DimensionMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionMilestone) -> None:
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

    def list(self) -> list[DimensionMilestone]:
        out: list[DimensionMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_milestone_store() -> DimensionMilestoneStore:
    return MemoryDimensionMilestoneStore(items={}, order=[])


@dataclass
class CachedDimensionMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionMilestoneStore
    entries: dict[str, DimensionMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionMilestone]:
        return self.inner.list()


def new_cached_dimension_milestone_store(
    inner: MemoryDimensionMilestoneStore,
    ttl: int,
    clock: Clock,
) -> DimensionMilestoneStore:
    return CachedDimensionMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DimensionMilestoneQuery:
    """Selects dimension milestones. Empty fields match all."""

    locale: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionMilestone]) -> list[DimensionMilestone]:
        matched: list[DimensionMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_milestones(
    store: DimensionMilestoneStore,
    query: DimensionMilestoneQuery,
) -> list[DimensionMilestone]:
    return query.apply(store.list())


@dataclass
class DimensionMilestoneReport:
    """Totals of dimension milestones by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_dimension_milestone_report(
    title: str,
    items: list[DimensionMilestone],
    clock: Clock,
) -> DimensionMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DimensionMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionMilestoneCoordinator:
    """Moves dimension milestones through their life cycle and keeps a journal of what it did."""

    store: DimensionMilestoneStore
    validator: DimensionMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionMilestoneStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionMilestoneStatus.CANCELLED)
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


def new_dimension_milestone_coordinator(
    store: DimensionMilestoneStore,
    clock: Clock,
) -> DimensionMilestoneCoordinator:
    return DimensionMilestoneCoordinator(
        store=store,
        validator=default_dimension_milestone_validator(),
        clock=clock,
        journal=[],
    )


def dimension_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6199.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6199.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_dimension_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cache_entry_preferences_for_milestone(items: list[CacheEntryPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_dimension_milestones_from_preference(items: list[CacheEntryPreference]) -> list[DimensionMilestone]:
    out: list[DimensionMilestone] = []
    for item in items:
        derived = new_dimension_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_dimension_milestone(item: DimensionMilestone) -> float:
    return capped_cache_entry_template_weight(9, True)
