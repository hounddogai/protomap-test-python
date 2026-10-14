"""Global partition plan records: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.estimate.pending_partition_plan_estimate import (
    pending_partition_plan_estimate_weight,
)
from acme_data.domains.streaming.partition_plan.estimate.pending_partition_plan_item import PendingPartitionPlanItem
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class GlobalPartitionPlanRecordStatus(StrEnum):
    """Where a global partition plan record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalPartitionPlanRecord:
    """One global partition plan record, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    partition: str
    window_days: int
    drift: float
    budget: float
    model_id: str
    status: GlobalPartitionPlanRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPartitionPlanRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalPartitionPlanRecordStatus) -> bool:
        match self.status:
            case GlobalPartitionPlanRecordStatus.DRAFT:
                return next_ == GlobalPartitionPlanRecordStatus.SUSPENDED
            case GlobalPartitionPlanRecordStatus.PENDING:
                return next_ == GlobalPartitionPlanRecordStatus.ACTIVE
            case GlobalPartitionPlanRecordStatus.ACTIVE:
                match next_:
                    case GlobalPartitionPlanRecordStatus.SUSPENDED:
                        return True
                return False
            case GlobalPartitionPlanRecordStatus.SUSPENDED:
                match next_:
                    case GlobalPartitionPlanRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalPartitionPlanRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global partition plan record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global partition plan record'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.budget - float(self.window_days), 2)

    def copy(self) -> GlobalPartitionPlanRecord:
        return GlobalPartitionPlanRecord(
            code=self.code,
            label=self.label,
            archived=self.archived,
            partition=self.partition,
            window_days=self.window_days,
            drift=self.drift,
            budget=self.budget,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_partition_plan_record(code: str, label: str) -> GlobalPartitionPlanRecord:
    """Starts a global partition plan record in status draft."""
    return GlobalPartitionPlanRecord(
        code=code,
        label=label,
        archived=False,
        partition="",
        window_days=0,
        drift=0.0,
        budget=0.0,
        model_id="",
        status=GlobalPartitionPlanRecordStatus.DRAFT,
    )


class GlobalPartitionPlanRecordRule(Protocol):
    """A rule a global partition plan record must pass. Check returns its problems, or none."""

    def check(self, item: GlobalPartitionPlanRecord) -> list[str]: ...


@dataclass
class GlobalPartitionPlanRecordPartitionLengthRule:
    max_length: int

    def check(self, item: GlobalPartitionPlanRecord) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPartitionPlanRecordRequiredCodeRule:
    message: str

    def check(self, item: GlobalPartitionPlanRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalPartitionPlanRecordBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlobalPartitionPlanRecord) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalPartitionPlanRecordValidator:
    """Runs every rule of a global partition plan record."""

    rules: list[GlobalPartitionPlanRecordRule]

    def validate(self, item: GlobalPartitionPlanRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalPartitionPlanRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalPartitionPlanRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_partition_plan_record_validator() -> GlobalPartitionPlanRecordValidator:
    return GlobalPartitionPlanRecordValidator(
        rules=[GlobalPartitionPlanRecordPartitionLengthRule(max_length=16), GlobalPartitionPlanRecordRequiredCodeRule(message="global partition plan record needs an entry"), GlobalPartitionPlanRecordBudgetRangeRule(min=3.7, max=743.5)],
    )


class GlobalPartitionPlanRecordStore(Protocol):
    """Keeps global partition plan records by code."""

    def find(self, code: str) -> GlobalPartitionPlanRecord | None: ...

    def save(self, item: GlobalPartitionPlanRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalPartitionPlanRecord]: ...


@dataclass
class MemoryGlobalPartitionPlanRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalPartitionPlanRecord]
    order: list[str]

    def find(self, code: str) -> GlobalPartitionPlanRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalPartitionPlanRecord) -> None:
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

    def list(self) -> list[GlobalPartitionPlanRecord]:
        out: list[GlobalPartitionPlanRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_partition_plan_record_store() -> GlobalPartitionPlanRecordStore:
    return MemoryGlobalPartitionPlanRecordStore(items={}, order=[])


@dataclass
class CachedGlobalPartitionPlanRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalPartitionPlanRecordStore
    entries: dict[str, GlobalPartitionPlanRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalPartitionPlanRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalPartitionPlanRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalPartitionPlanRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalPartitionPlanRecord]:
        return self.inner.list()


def new_cached_global_partition_plan_record_store(
    inner: MemoryGlobalPartitionPlanRecordStore,
    ttl: int,
    clock: Clock,
) -> GlobalPartitionPlanRecordStore:
    return CachedGlobalPartitionPlanRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalPartitionPlanRecordQuery:
    """Selects global partition plan records. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalPartitionPlanRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalPartitionPlanRecord]) -> list[GlobalPartitionPlanRecord]:
        matched: list[GlobalPartitionPlanRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_partition_plan_records(
    store: GlobalPartitionPlanRecordStore,
    query: GlobalPartitionPlanRecordQuery,
) -> list[GlobalPartitionPlanRecord]:
    return query.apply(store.list())


@dataclass
class GlobalPartitionPlanRecordView:
    """How screens and exports show a global partition plan record."""

    code_text: str
    label: str
    archived: str
    partition_text: str
    window_days_text: str
    drift: str
    budget_text: str
    model_id: str
    status_label: str


def to_global_partition_plan_record_view(item: GlobalPartitionPlanRecord) -> GlobalPartitionPlanRecordView:
    return GlobalPartitionPlanRecordView(
        code_text=truncate(item.code, 120),
        label=item.label,
        archived=f"{item.archived}",
        partition_text=item.partition,
        window_days_text=str(item.window_days),
        drift=format(item.drift, ".2f"),
        budget_text=format(item.budget, ".2f"),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_partition_plan_record_views(
    items: list[GlobalPartitionPlanRecord],
) -> list[GlobalPartitionPlanRecordView]:
    views: list[GlobalPartitionPlanRecordView] = []
    for item in items:
        views.append(to_global_partition_plan_record_view(item))
    return views


def sum_global_partition_plan_record_view(view: GlobalPartitionPlanRecordView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_drift = float(view.drift)
    parsed_budget = float(view.budget_text)
    return float(parsed_window_days) + parsed_drift + parsed_budget


def global_partition_plan_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def global_partition_plan_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_partition_plan_record(score: float) -> str:
    """Names the band a global partition plan record score falls in."""
    if score < 24.8:
        return "watch"
    if score < 59.5:
        return "minimal"
    if score < 98.8:
        return "ok"
    return "elevated"


def global_partition_plan_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38530.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38530.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_partition_plan_items_for_record(items: list[PendingPartitionPlanItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_global_partition_plan_records_from_item(
    items: list[PendingPartitionPlanItem],
) -> list[GlobalPartitionPlanRecord]:
    out: list[GlobalPartitionPlanRecord] = []
    for item in items:
        derived = new_global_partition_plan_record(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_global_partition_plan_record(item: GlobalPartitionPlanRecord) -> float:
    return pending_partition_plan_estimate_weight(9, True)
