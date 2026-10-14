"""Dimension allocations: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_claim.adaptive_query_plan_audit import (
    adaptive_query_plan_audit_weight,
)
from acme_data.domains.semantic.query_plan.plan_claim.scheduled_query_plan_notice import ScheduledQueryPlanNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DimensionAllocationStatus(StrEnum):
    """Where a dimension allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DimensionAllocation:
    """One dimension allocation, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    unit: str
    quantity: int
    starts_at: int
    bytes_scanned: int
    grace_days: int
    accuracy: float
    score: float
    status: DimensionAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DimensionAllocationStatus) -> bool:
        match self.status:
            case DimensionAllocationStatus.PLANNED:
                match next_:
                    case DimensionAllocationStatus.COMPLETED:
                        return True
                return False
            case DimensionAllocationStatus.SCHEDULED:
                return next_ == DimensionAllocationStatus.IN_PROGRESS or next_ == DimensionAllocationStatus.CANCELLED
            case DimensionAllocationStatus.IN_PROGRESS:
                match next_:
                    case DimensionAllocationStatus.CANCELLED:
                        return True
                return False
            case DimensionAllocationStatus.COMPLETED:
                match next_:
                    case DimensionAllocationStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'dimension allocation'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.grace_days) * float(self.starts_at), 2)

    def copy(self) -> DimensionAllocation:
        return DimensionAllocation(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            unit=self.unit,
            quantity=self.quantity,
            starts_at=self.starts_at,
            bytes_scanned=self.bytes_scanned,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_dimension_allocation(code: str, label: str) -> DimensionAllocation:
    """Starts a dimension allocation in status planned."""
    return DimensionAllocation(
        code=code,
        label=label,
        maximum=0.0,
        unit="",
        quantity=0,
        starts_at=0,
        bytes_scanned=0,
        grace_days=0,
        accuracy=0.0,
        score=0.0,
        status=DimensionAllocationStatus.PLANNED,
    )


class DimensionAllocationRule(Protocol):
    """A rule a dimension allocation must pass. Check returns its problems, or none."""

    def check(self, item: DimensionAllocation) -> list[str]: ...


@dataclass
class DimensionAllocationRequiredCodeRule:
    message: str

    def check(self, item: DimensionAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionAllocationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DimensionAllocation) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionAllocationCodeLengthRule:
    max_length: int

    def check(self, item: DimensionAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionAllocationValidator:
    """Runs every rule of a dimension allocation."""

    rules: list[DimensionAllocationRule]

    def validate(self, item: DimensionAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_allocation_validator() -> DimensionAllocationValidator:
    return DimensionAllocationValidator(
        rules=[DimensionAllocationRequiredCodeRule(message="dimension allocation needs this field"), DimensionAllocationBytesScannedRangeRule(min=255, max=1000), DimensionAllocationCodeLengthRule(max_length=1000)],
    )


class DimensionAllocationStore(Protocol):
    """Keeps dimension allocations by code."""

    def find(self, code: str) -> DimensionAllocation | None: ...

    def save(self, item: DimensionAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionAllocation]: ...


@dataclass
class MemoryDimensionAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionAllocation]
    order: list[str]

    def find(self, code: str) -> DimensionAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionAllocation) -> None:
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

    def list(self) -> list[DimensionAllocation]:
        out: list[DimensionAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_allocation_store() -> DimensionAllocationStore:
    return MemoryDimensionAllocationStore(items={}, order=[])


@dataclass
class CachedDimensionAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionAllocationStore
    entries: dict[str, DimensionAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionAllocation]:
        return self.inner.list()


def new_cached_dimension_allocation_store(
    inner: MemoryDimensionAllocationStore,
    ttl: int,
    clock: Clock,
) -> DimensionAllocationStore:
    return CachedDimensionAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DimensionAllocationQuery:
    """Selects dimension allocations. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionAllocation]) -> list[DimensionAllocation]:
        matched: list[DimensionAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_allocations(
    store: DimensionAllocationStore,
    query: DimensionAllocationQuery,
) -> list[DimensionAllocation]:
    return query.apply(store.list())


@dataclass
class DimensionAllocationView:
    """How screens and exports show a dimension allocation."""

    code_text: str
    label: str
    maximum_text: str
    unit_text: str
    quantity: str
    starts_at: str
    bytes_scanned: str
    grace_days: str
    accuracy_text: str
    score: str
    status_label: str


def to_dimension_allocation_view(item: DimensionAllocation) -> DimensionAllocationView:
    return DimensionAllocationView(
        code_text=item.code,
        label=item.label,
        maximum_text=format(item.maximum, ".2f"),
        unit_text=item.unit,
        quantity=str(item.quantity),
        starts_at=str(item.starts_at),
        bytes_scanned=str(item.bytes_scanned),
        grace_days=str(item.grace_days),
        accuracy_text=format(item.accuracy, ".2f"),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_allocation_views(items: list[DimensionAllocation]) -> list[DimensionAllocationView]:
    views: list[DimensionAllocationView] = []
    for item in items:
        views.append(to_dimension_allocation_view(item))
    return views


def sum_dimension_allocation_view(view: DimensionAllocationView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_quantity = int(view.quantity)
    parsed_starts_at = int(view.starts_at)
    return parsed_maximum + float(parsed_quantity) + float(parsed_starts_at)


@dataclass
class DimensionAllocationDesk:
    """Moves dimension allocations through their life cycle and keeps a journal of what it did."""

    store: DimensionAllocationStore
    validator: DimensionAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionAllocationStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionAllocationStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_dimension_allocation_desk(store: DimensionAllocationStore, clock: Clock) -> DimensionAllocationDesk:
    return DimensionAllocationDesk(
        store=store,
        validator=default_dimension_allocation_validator(),
        clock=clock,
        journal=[],
    )


def dimension_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_allocation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_dimension_allocation(score: float) -> str:
    """Names the band a dimension allocation score falls in."""
    if score < 7.2:
        return "ok"
    if score < 8.2:
        return "critical"
    if score < 8.7:
        return "medium"
    return "minimal"


def summarize_scheduled_query_plan_notices_for_allocation(
    items: list[ScheduledQueryPlanNotice],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_dimension_allocations_from_notice(items: list[ScheduledQueryPlanNotice]) -> list[DimensionAllocation]:
    out: list[DimensionAllocation] = []
    for item in items:
        derived = new_dimension_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def score_dimension_allocation(item: DimensionAllocation) -> float:
    return adaptive_query_plan_audit_weight(1, True)
