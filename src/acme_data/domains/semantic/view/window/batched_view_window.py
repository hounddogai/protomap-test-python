"""Batched view windows: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.variance.query_plan_proposal import QueryPlanProposal
from acme_data.domains.semantic.query_plan.variance.tiered_query_plan_ledger import (
    normalize_tiered_query_plan_ledger_code,
)
from acme_data.domains.semantic.view.view_segment.weighted_view_target import (
    WeightedViewTarget,
    weighted_view_target_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class BatchedViewWindowStatus(StrEnum):
    """Where a batched view window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedViewWindow:
    """The record of a batched view window and its current status."""

    code: str
    label: str
    description: str
    column: str
    reviewer: str
    quantity: int
    status: BatchedViewWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedViewWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedViewWindowStatus) -> bool:
        match self.status:
            case BatchedViewWindowStatus.IDLE:
                match next_:
                    case BatchedViewWindowStatus.WARMING | BatchedViewWindowStatus.STOPPED:
                        return True
                return False
            case BatchedViewWindowStatus.WARMING:
                match next_:
                    case BatchedViewWindowStatus.READY | BatchedViewWindowStatus.DRAINING:
                        return True
                return False
            case BatchedViewWindowStatus.READY:
                match next_:
                    case BatchedViewWindowStatus.DRAINING:
                        return True
                return False
            case BatchedViewWindowStatus.DRAINING:
                match next_:
                    case BatchedViewWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedViewWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched view window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched view window'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> BatchedViewWindow:
        return BatchedViewWindow(
            code=self.code,
            label=self.label,
            description=self.description,
            column=self.column,
            reviewer=self.reviewer,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_view_window(code: str, label: str) -> BatchedViewWindow:
    """Starts a batched view window in status idle."""
    return BatchedViewWindow(
        code=code,
        label=label,
        description="",
        column="",
        reviewer="",
        quantity=0,
        status=BatchedViewWindowStatus.IDLE,
    )


class BatchedViewWindowRule(Protocol):
    """A rule a batched view window must pass. Check returns its problems, or none."""

    def check(self, item: BatchedViewWindow) -> list[str]: ...


@dataclass
class BatchedViewWindowCodeLengthRule:
    max_length: int

    def check(self, item: BatchedViewWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedViewWindowCodePrefixRule:
    prefix: str

    def check(self, item: BatchedViewWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedViewWindowDescriptionLengthRule:
    max_length: int

    def check(self, item: BatchedViewWindow) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedViewWindowRequiredLabelRule:
    message: str

    def check(self, item: BatchedViewWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedViewWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class BatchedViewWindowRequiredCodeRule:
    message: str

    def check(self, item: BatchedViewWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedViewWindowValidator:
    """Runs every rule of a batched view window."""

    rules: list[BatchedViewWindowRule]

    def validate(self, item: BatchedViewWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedViewWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedViewWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_view_window_validator() -> BatchedViewWindowValidator:
    return BatchedViewWindowValidator(
        rules=[BatchedViewWindowCodeLengthRule(max_length=3600), BatchedViewWindowCodePrefixRule(prefix="ACM"), BatchedViewWindowDescriptionLengthRule(max_length=16), BatchedViewWindowRequiredLabelRule(message="batched view window needs this field"), BatchedViewWindowAllowedLabelRule(allowed=["scheduled", "lenient", "manual"]), BatchedViewWindowRequiredCodeRule(message="batched view window needs a value")],
    )


class BatchedViewWindowStore(Protocol):
    """Keeps batched view windows by code."""

    def find(self, code: str) -> BatchedViewWindow | None: ...

    def save(self, item: BatchedViewWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedViewWindow]: ...


@dataclass
class MemoryBatchedViewWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedViewWindow]
    order: list[str]

    def find(self, code: str) -> BatchedViewWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedViewWindow) -> None:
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

    def list(self) -> list[BatchedViewWindow]:
        out: list[BatchedViewWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_view_window_store() -> BatchedViewWindowStore:
    return MemoryBatchedViewWindowStore(items={}, order=[])


@dataclass
class CachedBatchedViewWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedViewWindowStore
    entries: dict[str, BatchedViewWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedViewWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedViewWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedViewWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedViewWindow]:
        return self.inner.list()


def new_cached_batched_view_window_store(
    inner: MemoryBatchedViewWindowStore,
    ttl: int,
    clock: Clock,
) -> BatchedViewWindowStore:
    return CachedBatchedViewWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BatchedViewWindowQuery:
    """Selects batched view windows. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedViewWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedViewWindow]) -> list[BatchedViewWindow]:
        matched: list[BatchedViewWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_view_windows(
    store: BatchedViewWindowStore,
    query: BatchedViewWindowQuery,
) -> list[BatchedViewWindow]:
    return query.apply(store.list())


@dataclass
class BatchedViewWindowView:
    """How screens and exports show a batched view window."""

    code: str
    label: str
    description_text: str
    column: str
    reviewer_text: str
    quantity: str
    status_label: str


def to_batched_view_window_view(item: BatchedViewWindow) -> BatchedViewWindowView:
    return BatchedViewWindowView(
        code=item.code,
        label=item.label,
        description_text=item.description,
        column=truncate(item.column, 80),
        reviewer_text=item.reviewer,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_batched_view_window_views(items: list[BatchedViewWindow]) -> list[BatchedViewWindowView]:
    views: list[BatchedViewWindowView] = []
    for item in items:
        views.append(to_batched_view_window_view(item))
    return views


def sum_batched_view_window_view(view: BatchedViewWindowView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class BatchedViewWindowService:
    """Moves batched view windows through their life cycle and keeps a journal of what it did."""

    store: BatchedViewWindowStore
    validator: BatchedViewWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view window {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedViewWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched view window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedViewWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_batched_view_window_service(store: BatchedViewWindowStore, clock: Clock) -> BatchedViewWindowService:
    return BatchedViewWindowService(
        store=store,
        validator=default_batched_view_window_validator(),
        clock=clock,
        journal=[],
    )


def batched_view_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def batched_view_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_view_window(score: float) -> str:
    """Names the band a batched view window score falls in."""
    if score < 18.6:
        return "watch"
    if score < 68.2:
        return "minimal"
    return "low"


def summarize_weighted_view_targets_for_window(items: list[WeightedViewTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_batched_view_windows_from_target(items: list[WeightedViewTarget]) -> list[BatchedViewWindow]:
    out: list[BatchedViewWindow] = []
    for item in items:
        derived = new_batched_view_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def apply_batched_view_window(item: BatchedViewWindow) -> float:
    return weighted_view_target_weight(2, True)


def summarize_query_plan_proposals_for_window(items: list[QueryPlanProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_batched_view_windows_from_proposal(items: list[QueryPlanProposal]) -> list[BatchedViewWindow]:
    out: list[BatchedViewWindow] = []
    for item in items:
        derived = new_batched_view_window(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_batched_view_window(item: BatchedViewWindow) -> str:
    return normalize_tiered_query_plan_ledger_code(item.code)
