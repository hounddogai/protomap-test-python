"""Batched dimension slots: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.rollup.primary_join_path_assignment import PrimaryJoinPathAssignment
from acme_data.domains.semantic.join_path.rollup.strict_join_path_profile import classify_strict_join_path_profile
from acme_data.domains.semantic.measure.request.fallback_measure_plan import (
    FallbackMeasurePlan,
    fallback_measure_plan_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedDimensionSlotStatus(StrEnum):
    """Where a batched dimension slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedDimensionSlot:
    """One batched dimension slot, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    approved: bool
    currency: str
    quantity: int
    ends_at: int
    status: BatchedDimensionSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDimensionSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedDimensionSlotStatus) -> bool:
        match self.status:
            case BatchedDimensionSlotStatus.OPEN:
                return next_ == BatchedDimensionSlotStatus.RESOLVED or next_ == BatchedDimensionSlotStatus.REOPENED
            case BatchedDimensionSlotStatus.IN_REVIEW:
                match next_:
                    case BatchedDimensionSlotStatus.RESOLVED:
                        return True
                return False
            case BatchedDimensionSlotStatus.RESOLVED:
                match next_:
                    case BatchedDimensionSlotStatus.REOPENED:
                        return True
                return False
            case BatchedDimensionSlotStatus.REOPENED:
                return next_ == BatchedDimensionSlotStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedDimensionSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched dimension slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.ends_at) - float(self.quantity), 2)

    def copy(self) -> BatchedDimensionSlot:
        return BatchedDimensionSlot(
            code=self.code,
            label=self.label,
            column=self.column,
            approved=self.approved,
            currency=self.currency,
            quantity=self.quantity,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_dimension_slot(code: str, label: str) -> BatchedDimensionSlot:
    """Starts a batched dimension slot in status open."""
    return BatchedDimensionSlot(
        code=code,
        label=label,
        column="",
        approved=False,
        currency="",
        quantity=0,
        ends_at=0,
        status=BatchedDimensionSlotStatus.OPEN,
    )


class BatchedDimensionSlotRule(Protocol):
    """A rule a batched dimension slot must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDimensionSlot) -> list[str]: ...


@dataclass
class BatchedDimensionSlotColumnLengthRule:
    max_length: int

    def check(self, item: BatchedDimensionSlot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDimensionSlotRequiredLabelRule:
    message: str

    def check(self, item: BatchedDimensionSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDimensionSlotLabelLengthRule:
    max_length: int

    def check(self, item: BatchedDimensionSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDimensionSlotRequiredCurrencyRule:
    message: str

    def check(self, item: BatchedDimensionSlot) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDimensionSlotCodeLengthRule:
    max_length: int

    def check(self, item: BatchedDimensionSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDimensionSlotValidator:
    """Runs every rule of a batched dimension slot."""

    rules: list[BatchedDimensionSlotRule]

    def validate(self, item: BatchedDimensionSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDimensionSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDimensionSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_dimension_slot_validator() -> BatchedDimensionSlotValidator:
    return BatchedDimensionSlotValidator(
        rules=[BatchedDimensionSlotColumnLengthRule(max_length=1000), BatchedDimensionSlotRequiredLabelRule(message="batched dimension slot needs this field"), BatchedDimensionSlotLabelLengthRule(max_length=32), BatchedDimensionSlotRequiredCurrencyRule(message="batched dimension slot needs a value"), BatchedDimensionSlotCodeLengthRule(max_length=64)],
    )


class BatchedDimensionSlotStore(Protocol):
    """Keeps batched dimension slots by code."""

    def find(self, code: str) -> BatchedDimensionSlot | None: ...

    def save(self, item: BatchedDimensionSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDimensionSlot]: ...


@dataclass
class MemoryBatchedDimensionSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDimensionSlot]
    order: list[str]

    def find(self, code: str) -> BatchedDimensionSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDimensionSlot) -> None:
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

    def list(self) -> list[BatchedDimensionSlot]:
        out: list[BatchedDimensionSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_dimension_slot_store() -> BatchedDimensionSlotStore:
    return MemoryBatchedDimensionSlotStore(items={}, order=[])


@dataclass
class CachedBatchedDimensionSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDimensionSlotStore
    entries: dict[str, BatchedDimensionSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDimensionSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDimensionSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDimensionSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDimensionSlot]:
        return self.inner.list()


def new_cached_batched_dimension_slot_store(
    inner: MemoryBatchedDimensionSlotStore,
    ttl: int,
    clock: Clock,
) -> BatchedDimensionSlotStore:
    return CachedBatchedDimensionSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDimensionSlotQuery:
    """Selects batched dimension slots. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDimensionSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDimensionSlot]) -> list[BatchedDimensionSlot]:
        matched: list[BatchedDimensionSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_dimension_slots(
    store: BatchedDimensionSlotStore,
    query: BatchedDimensionSlotQuery,
) -> list[BatchedDimensionSlot]:
    return query.apply(store.list())


@dataclass
class BatchedDimensionSlotView:
    """How screens and exports show a batched dimension slot."""

    code: str
    label: str
    column_text: str
    approved: str
    currency_text: str
    quantity_text: str
    ends_at: str
    status_label: str


def to_batched_dimension_slot_view(item: BatchedDimensionSlot) -> BatchedDimensionSlotView:
    return BatchedDimensionSlotView(
        code=truncate(item.code, 64),
        label=item.label,
        column_text=item.column,
        approved=f"{item.approved}",
        currency_text=truncate(item.currency, 80),
        quantity_text=str(item.quantity),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_dimension_slot_views(items: list[BatchedDimensionSlot]) -> list[BatchedDimensionSlotView]:
    views: list[BatchedDimensionSlotView] = []
    for item in items:
        views.append(to_batched_dimension_slot_view(item))
    return views


def sum_batched_dimension_slot_view(view: BatchedDimensionSlotView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_quantity) + float(parsed_ends_at)


@dataclass
class BatchedDimensionSlotReport:
    """Totals of batched dimension slots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_batched_dimension_slot_report(
    title: str,
    items: list[BatchedDimensionSlot],
    clock: Clock,
) -> BatchedDimensionSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BatchedDimensionSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_dimension_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_batched_dimension_slot_code(code: str) -> str:
    """Puts a batched dimension slot code in its canonical BDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BDS-"):
        return clean
    return f"BDS-{clean.replace(' ', '-')}"


def summarize_primary_join_path_assignments_for_slot(items: list[PrimaryJoinPathAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_batched_dimension_slots_from_assignment(
    items: list[PrimaryJoinPathAssignment],
) -> list[BatchedDimensionSlot]:
    out: list[BatchedDimensionSlot] = []
    for item in items:
        derived = new_batched_dimension_slot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_batched_dimension_slot(item: BatchedDimensionSlot) -> str:
    return classify_strict_join_path_profile(item.net_exposure())


def summarize_fallback_measure_plans_for_slot(items: list[FallbackMeasurePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_batched_dimension_slots_from_plan(items: list[FallbackMeasurePlan]) -> list[BatchedDimensionSlot]:
    out: list[BatchedDimensionSlot] = []
    for item in items:
        derived = new_batched_dimension_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_batched_dimension_slot(item: BatchedDimensionSlot) -> float:
    return fallback_measure_plan_weight(2, True)
