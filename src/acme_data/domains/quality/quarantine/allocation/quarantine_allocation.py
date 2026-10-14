"""Quarantine allocations: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.score.expectation_milestone import (
    ExpectationMilestone,
    normalize_expectation_milestone_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineAllocationStatus(StrEnum):
    """Where a quarantine allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QuarantineAllocation:
    """One quarantine allocation, with what the planners need to act on it."""

    code: str
    name: str
    ends_at: int
    minimum: float
    description: str
    archived: bool
    row_count: int
    external_ref: str
    expires_at: int
    segment: str
    bytes_scanned: int
    status: QuarantineAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QuarantineAllocationStatus) -> bool:
        match self.status:
            case QuarantineAllocationStatus.PLANNED:
                return next_ == QuarantineAllocationStatus.COMPLETED
            case QuarantineAllocationStatus.SCHEDULED:
                return next_ == QuarantineAllocationStatus.COMPLETED or next_ == QuarantineAllocationStatus.CANCELLED
            case QuarantineAllocationStatus.IN_PROGRESS:
                return next_ == QuarantineAllocationStatus.COMPLETED or next_ == QuarantineAllocationStatus.CANCELLED
            case QuarantineAllocationStatus.COMPLETED:
                return next_ == QuarantineAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: QuarantineAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) - float(self.ends_at), 2)

    def copy(self) -> QuarantineAllocation:
        return QuarantineAllocation(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            minimum=self.minimum,
            description=self.description,
            archived=self.archived,
            row_count=self.row_count,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            segment=self.segment,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_quarantine_allocation(code: str, name: str) -> QuarantineAllocation:
    """Starts a quarantine allocation in status planned."""
    return QuarantineAllocation(
        code=code,
        name=name,
        ends_at=0,
        minimum=0.0,
        description="",
        archived=False,
        row_count=0,
        external_ref="",
        expires_at=0,
        segment="",
        bytes_scanned=0,
        status=QuarantineAllocationStatus.PLANNED,
    )


class QuarantineAllocationRule(Protocol):
    """A rule a quarantine allocation must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineAllocation) -> list[str]: ...


@dataclass
class QuarantineAllocationRequiredCodeRule:
    message: str

    def check(self, item: QuarantineAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineAllocationDescriptionLengthRule:
    max_length: int

    def check(self, item: QuarantineAllocation) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineAllocationNameLengthRule:
    max_length: int

    def check(self, item: QuarantineAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineAllocationRequiredExternalRefRule:
    message: str

    def check(self, item: QuarantineAllocation) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineAllocationExternalRefLengthRule:
    max_length: int

    def check(self, item: QuarantineAllocation) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineAllocationValidator:
    """Runs every rule of a quarantine allocation."""

    rules: list[QuarantineAllocationRule]

    def validate(self, item: QuarantineAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_allocation_validator() -> QuarantineAllocationValidator:
    return QuarantineAllocationValidator(
        rules=[QuarantineAllocationRequiredCodeRule(message="quarantine allocation needs an entry"), QuarantineAllocationDescriptionLengthRule(max_length=16), QuarantineAllocationNameLengthRule(max_length=16), QuarantineAllocationRequiredExternalRefRule(message="quarantine allocation needs a value"), QuarantineAllocationExternalRefLengthRule(max_length=255)],
    )


class QuarantineAllocationStore(Protocol):
    """Keeps quarantine allocations by code."""

    def find(self, code: str) -> QuarantineAllocation | None: ...

    def save(self, item: QuarantineAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineAllocation]: ...


@dataclass
class MemoryQuarantineAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineAllocation]
    order: list[str]

    def find(self, code: str) -> QuarantineAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineAllocation) -> None:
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

    def list(self) -> list[QuarantineAllocation]:
        out: list[QuarantineAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_allocation_store() -> QuarantineAllocationStore:
    return MemoryQuarantineAllocationStore(items={}, order=[])


@dataclass
class CachedQuarantineAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineAllocationStore
    entries: dict[str, QuarantineAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineAllocation]:
        return self.inner.list()


def new_cached_quarantine_allocation_store(
    inner: MemoryQuarantineAllocationStore,
    ttl: int,
    clock: Clock,
) -> QuarantineAllocationStore:
    return CachedQuarantineAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class QuarantineAllocationQuery:
    """Selects quarantine allocations. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineAllocation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineAllocation]) -> list[QuarantineAllocation]:
        matched: list[QuarantineAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_allocations(
    store: QuarantineAllocationStore,
    query: QuarantineAllocationQuery,
) -> list[QuarantineAllocation]:
    return query.apply(store.list())


@dataclass
class QuarantineAllocationView:
    """How screens and exports show a quarantine allocation."""

    code: str
    name: str
    ends_at: str
    minimum: str
    description_text: str
    archived_text: str
    row_count_text: str
    external_ref_text: str
    expires_at_text: str
    segment: str
    bytes_scanned: str
    status_label: str


def to_quarantine_allocation_view(item: QuarantineAllocation) -> QuarantineAllocationView:
    return QuarantineAllocationView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 120),
        ends_at=str(item.ends_at),
        minimum=format(item.minimum, ".2f"),
        description_text=item.description,
        archived_text=f"{item.archived}",
        row_count_text=str(item.row_count),
        external_ref_text=item.external_ref,
        expires_at_text=str(item.expires_at),
        segment=item.segment,
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_allocation_views(items: list[QuarantineAllocation]) -> list[QuarantineAllocationView]:
    views: list[QuarantineAllocationView] = []
    for item in items:
        views.append(to_quarantine_allocation_view(item))
    return views


def sum_quarantine_allocation_view(view: QuarantineAllocationView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_minimum = float(view.minimum)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_ends_at) + parsed_minimum + float(parsed_row_count)


@dataclass
class QuarantineAllocationReport:
    """Totals of quarantine allocations by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_quarantine_allocation_report(
    title: str,
    items: list[QuarantineAllocation],
    clock: Clock,
) -> QuarantineAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class QuarantineAllocationService:
    """Moves quarantine allocations through their life cycle and keeps a journal of what it did."""

    store: QuarantineAllocationStore
    validator: QuarantineAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_quarantine_allocation_service(
    store: QuarantineAllocationStore,
    clock: Clock,
) -> QuarantineAllocationService:
    return QuarantineAllocationService(
        store=store,
        validator=default_quarantine_allocation_validator(),
        clock=clock,
        journal=[],
    )


def quarantine_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_quarantine_allocation(score: float) -> str:
    """Names the band a quarantine allocation score falls in."""
    if score < 1.6:
        return "critical"
    if score < 37.2:
        return "medium"
    if score < 61.6:
        return "ok"
    return "minimal"


def merge_quarantine_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def quarantine_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_expectation_milestones_for_allocation(items: list[ExpectationMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_quarantine_allocations_from_milestone(items: list[ExpectationMilestone]) -> list[QuarantineAllocation]:
    out: list[QuarantineAllocation] = []
    for item in items:
        derived = new_quarantine_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_quarantine_allocation(item: QuarantineAllocation) -> str:
    return normalize_expectation_milestone_code(item.code)
