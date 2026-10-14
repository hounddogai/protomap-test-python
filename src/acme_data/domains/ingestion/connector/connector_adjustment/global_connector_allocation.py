"""Global connector allocations: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_override.seasonal_backfill_cycle import (
    normalize_seasonal_backfill_cycle_code,
)
from acme_data.domains.ingestion.backfill.backfill_override.tiered_backfill_override import TieredBackfillOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalConnectorAllocationStatus(StrEnum):
    """Where a global connector allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalConnectorAllocation:
    """A global connector allocation. Its code is unique within a tenant."""

    code: str
    label: str
    notes: str
    freshness_hours: int
    duration_minutes: int
    pinned: bool
    batch_size: int
    status: GlobalConnectorAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalConnectorAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalConnectorAllocationStatus) -> bool:
        match self.status:
            case GlobalConnectorAllocationStatus.CREATED:
                match next_:
                    case GlobalConnectorAllocationStatus.VALIDATED | GlobalConnectorAllocationStatus.RETIRED:
                        return True
                return False
            case GlobalConnectorAllocationStatus.VALIDATED:
                match next_:
                    case GlobalConnectorAllocationStatus.PUBLISHED | GlobalConnectorAllocationStatus.RETIRED:
                        return True
                return False
            case GlobalConnectorAllocationStatus.PUBLISHED:
                return next_ == GlobalConnectorAllocationStatus.RETIRED
        return False

    def move_to(self, next_: GlobalConnectorAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global connector allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.batch_size), 2)

    def copy(self) -> GlobalConnectorAllocation:
        return GlobalConnectorAllocation(
            code=self.code,
            label=self.label,
            notes=self.notes,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            pinned=self.pinned,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_connector_allocation(code: str, label: str) -> GlobalConnectorAllocation:
    """Starts a global connector allocation in status created."""
    return GlobalConnectorAllocation(
        code=code,
        label=label,
        notes="",
        freshness_hours=0,
        duration_minutes=0,
        pinned=False,
        batch_size=0,
        status=GlobalConnectorAllocationStatus.CREATED,
    )


class GlobalConnectorAllocationRule(Protocol):
    """A rule a global connector allocation must pass. Check returns its problems, or none."""

    def check(self, item: GlobalConnectorAllocation) -> list[str]: ...


@dataclass
class GlobalConnectorAllocationCodeLengthRule:
    max_length: int

    def check(self, item: GlobalConnectorAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalConnectorAllocationRequiredLabelRule:
    message: str

    def check(self, item: GlobalConnectorAllocation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConnectorAllocationPinnedGuardRule:
    limit: int

    def check(self, item: GlobalConnectorAllocation) -> list[str]:
        if item.pinned and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while pinned"]
        return []


@dataclass
class GlobalConnectorAllocationValidator:
    """Runs every rule of a global connector allocation."""

    rules: list[GlobalConnectorAllocationRule]

    def validate(self, item: GlobalConnectorAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalConnectorAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalConnectorAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_connector_allocation_validator() -> GlobalConnectorAllocationValidator:
    return GlobalConnectorAllocationValidator(
        rules=[GlobalConnectorAllocationCodeLengthRule(max_length=80), GlobalConnectorAllocationRequiredLabelRule(message="global connector allocation needs an entry"), GlobalConnectorAllocationPinnedGuardRule(limit=120)],
    )


class GlobalConnectorAllocationStore(Protocol):
    """Keeps global connector allocations by code."""

    def find(self, code: str) -> GlobalConnectorAllocation | None: ...

    def save(self, item: GlobalConnectorAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalConnectorAllocation]: ...


@dataclass
class MemoryGlobalConnectorAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalConnectorAllocation]
    order: list[str]

    def find(self, code: str) -> GlobalConnectorAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalConnectorAllocation) -> None:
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

    def list(self) -> list[GlobalConnectorAllocation]:
        out: list[GlobalConnectorAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_connector_allocation_store() -> GlobalConnectorAllocationStore:
    return MemoryGlobalConnectorAllocationStore(items={}, order=[])


@dataclass
class CachedGlobalConnectorAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalConnectorAllocationStore
    entries: dict[str, GlobalConnectorAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalConnectorAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalConnectorAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalConnectorAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalConnectorAllocation]:
        return self.inner.list()


def new_cached_global_connector_allocation_store(
    inner: MemoryGlobalConnectorAllocationStore,
    ttl: int,
    clock: Clock,
) -> GlobalConnectorAllocationStore:
    return CachedGlobalConnectorAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalConnectorAllocationQuery:
    """Selects global connector allocations. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalConnectorAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalConnectorAllocation]) -> list[GlobalConnectorAllocation]:
        matched: list[GlobalConnectorAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_connector_allocations(
    store: GlobalConnectorAllocationStore,
    query: GlobalConnectorAllocationQuery,
) -> list[GlobalConnectorAllocation]:
    return query.apply(store.list())


def global_connector_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def merge_global_connector_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_connector_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_connector_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-connector-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_backfill_overrides_for_allocation(items: list[TieredBackfillOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_connector_allocations_from_override(
    items: list[TieredBackfillOverride],
) -> list[GlobalConnectorAllocation]:
    out: list[GlobalConnectorAllocation] = []
    for item in items:
        derived = new_global_connector_allocation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_global_connector_allocation(item: GlobalConnectorAllocation) -> str:
    return normalize_seasonal_backfill_cycle_code(item.code)
