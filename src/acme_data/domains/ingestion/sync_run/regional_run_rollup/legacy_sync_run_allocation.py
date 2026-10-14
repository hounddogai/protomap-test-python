"""Legacy sync run allocations: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.exception.regional_backfill_estimate import (
    RegionalBackfillEstimate,
    classify_regional_backfill_estimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacySyncRunAllocationStatus(StrEnum):
    """Where a legacy sync run allocation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacySyncRunAllocation:
    """The record of a legacy sync run allocation and its current status."""

    code: str
    label: str
    watermark: int
    starts_at: int
    ends_at: int
    timezone: str
    unit: str
    status: LegacySyncRunAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacySyncRunAllocationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacySyncRunAllocationStatus) -> bool:
        match self.status:
            case LegacySyncRunAllocationStatus.IDLE:
                return next_ == LegacySyncRunAllocationStatus.STOPPED
            case LegacySyncRunAllocationStatus.WARMING:
                match next_:
                    case LegacySyncRunAllocationStatus.DRAINING | LegacySyncRunAllocationStatus.STOPPED:
                        return True
                return False
            case LegacySyncRunAllocationStatus.READY:
                return next_ == LegacySyncRunAllocationStatus.DRAINING
            case LegacySyncRunAllocationStatus.DRAINING:
                match next_:
                    case LegacySyncRunAllocationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacySyncRunAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy sync run allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(float(self.watermark) - float(self.ends_at), 2)

    def copy(self) -> LegacySyncRunAllocation:
        return LegacySyncRunAllocation(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            starts_at=self.starts_at,
            ends_at=self.ends_at,
            timezone=self.timezone,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_sync_run_allocation(code: str, label: str) -> LegacySyncRunAllocation:
    """Starts a legacy sync run allocation in status idle."""
    return LegacySyncRunAllocation(
        code=code,
        label=label,
        watermark=0,
        starts_at=0,
        ends_at=0,
        timezone="",
        unit="",
        status=LegacySyncRunAllocationStatus.IDLE,
    )


class LegacySyncRunAllocationRule(Protocol):
    """A rule a legacy sync run allocation must pass. Check returns its problems, or none."""

    def check(self, item: LegacySyncRunAllocation) -> list[str]: ...


@dataclass
class LegacySyncRunAllocationUnitLengthRule:
    max_length: int

    def check(self, item: LegacySyncRunAllocation) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacySyncRunAllocationEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacySyncRunAllocation) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class LegacySyncRunAllocationTimezoneLengthRule:
    max_length: int

    def check(self, item: LegacySyncRunAllocation) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacySyncRunAllocationAllowedUnitRule:
    allowed: list[str]

    def check(self, item: LegacySyncRunAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is not allowed"]
        return []


@dataclass
class LegacySyncRunAllocationWindowRule:
    max_span: int

    def check(self, item: LegacySyncRunAllocation) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class LegacySyncRunAllocationRequiredCodeRule:
    message: str

    def check(self, item: LegacySyncRunAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacySyncRunAllocationValidator:
    """Runs every rule of a legacy sync run allocation."""

    rules: list[LegacySyncRunAllocationRule]

    def validate(self, item: LegacySyncRunAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacySyncRunAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacySyncRunAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_sync_run_allocation_validator() -> LegacySyncRunAllocationValidator:
    return LegacySyncRunAllocationValidator(
        rules=[LegacySyncRunAllocationUnitLengthRule(max_length=16), LegacySyncRunAllocationEndsAtRangeRule(min=80, max=1000), LegacySyncRunAllocationTimezoneLengthRule(max_length=16), LegacySyncRunAllocationAllowedUnitRule(allowed=["primary", "batched", "weighted"]), LegacySyncRunAllocationWindowRule(max_span=86400), LegacySyncRunAllocationRequiredCodeRule(message="legacy sync run allocation needs this field")],
    )


class LegacySyncRunAllocationStore(Protocol):
    """Keeps legacy sync run allocations by code."""

    def find(self, code: str) -> LegacySyncRunAllocation | None: ...

    def save(self, item: LegacySyncRunAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacySyncRunAllocation]: ...


@dataclass
class MemoryLegacySyncRunAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacySyncRunAllocation]
    order: list[str]

    def find(self, code: str) -> LegacySyncRunAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacySyncRunAllocation) -> None:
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

    def list(self) -> list[LegacySyncRunAllocation]:
        out: list[LegacySyncRunAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_sync_run_allocation_store() -> LegacySyncRunAllocationStore:
    return MemoryLegacySyncRunAllocationStore(items={}, order=[])


@dataclass
class CachedLegacySyncRunAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacySyncRunAllocationStore
    entries: dict[str, LegacySyncRunAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacySyncRunAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacySyncRunAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacySyncRunAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacySyncRunAllocation]:
        return self.inner.list()


def new_cached_legacy_sync_run_allocation_store(
    inner: MemoryLegacySyncRunAllocationStore,
    ttl: int,
    clock: Clock,
) -> LegacySyncRunAllocationStore:
    return CachedLegacySyncRunAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacySyncRunAllocationQuery:
    """Selects legacy sync run allocations. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacySyncRunAllocation) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacySyncRunAllocation]) -> list[LegacySyncRunAllocation]:
        matched: list[LegacySyncRunAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_sync_run_allocations(
    store: LegacySyncRunAllocationStore,
    query: LegacySyncRunAllocationQuery,
) -> list[LegacySyncRunAllocation]:
    return query.apply(store.list())


@dataclass
class LegacySyncRunAllocationView:
    """How screens and exports show a legacy sync run allocation."""

    code_text: str
    label_text: str
    watermark: str
    starts_at: str
    ends_at_text: str
    timezone: str
    unit: str
    status_label: str


def to_legacy_sync_run_allocation_view(item: LegacySyncRunAllocation) -> LegacySyncRunAllocationView:
    return LegacySyncRunAllocationView(
        code_text=truncate(item.code, 64),
        label_text=item.label,
        watermark=str(item.watermark),
        starts_at=str(item.starts_at),
        ends_at_text=str(item.ends_at),
        timezone=truncate(item.timezone, 120),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_sync_run_allocation_views(items: list[LegacySyncRunAllocation]) -> list[LegacySyncRunAllocationView]:
    views: list[LegacySyncRunAllocationView] = []
    for item in items:
        views.append(to_legacy_sync_run_allocation_view(item))
    return views


def sum_legacy_sync_run_allocation_view(view: LegacySyncRunAllocationView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_starts_at = int(view.starts_at)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_watermark) + float(parsed_starts_at) + float(parsed_ends_at)


@dataclass
class LegacySyncRunAllocationWorkflow:
    """Moves legacy sync run allocations through their life cycle and keeps a journal of what it did."""

    store: LegacySyncRunAllocationStore
    validator: LegacySyncRunAllocationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy sync run allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacySyncRunAllocationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy sync run allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacySyncRunAllocationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_legacy_sync_run_allocation_workflow(
    store: LegacySyncRunAllocationStore,
    clock: Clock,
) -> LegacySyncRunAllocationWorkflow:
    return LegacySyncRunAllocationWorkflow(
        store=store,
        validator=default_legacy_sync_run_allocation_validator(),
        clock=clock,
        journal=[],
    )


def legacy_sync_run_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_sync_run_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-sync-run-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_legacy_sync_run_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_backfill_estimates_for_allocation(items: list[RegionalBackfillEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_legacy_sync_run_allocations_from_estimate(
    items: list[RegionalBackfillEstimate],
) -> list[LegacySyncRunAllocation]:
    out: list[LegacySyncRunAllocation] = []
    for item in items:
        derived = new_legacy_sync_run_allocation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_legacy_sync_run_allocation(item: LegacySyncRunAllocation) -> str:
    return classify_regional_backfill_estimate(item.projected_exposure())
