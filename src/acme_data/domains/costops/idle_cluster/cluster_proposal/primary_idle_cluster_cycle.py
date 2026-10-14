"""Primary idle cluster cycles: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.rule.manual_warehouse_credit_window import (
    classify_manual_warehouse_credit_window,
)
from acme_data.domains.costops.warehouse_credit.rule.regional_warehouse_credit_slot import (
    RegionalWarehouseCreditSlot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PrimaryIdleClusterCycleStatus(StrEnum):
    """Where a primary idle cluster cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryIdleClusterCycle:
    """The record of a primary idle cluster cycle and its current status."""

    code: str
    label: str
    version: int
    created_at: int
    feature_name: str
    freshness_hours: int
    contact_email: str
    tags: list[str]
    starts_at: int
    unit: str
    status: PrimaryIdleClusterCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIdleClusterCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIdleClusterCycleStatus) -> bool:
        match self.status:
            case PrimaryIdleClusterCycleStatus.PLANNED:
                return next_ == PrimaryIdleClusterCycleStatus.SCHEDULED or next_ == PrimaryIdleClusterCycleStatus.CANCELLED
            case PrimaryIdleClusterCycleStatus.SCHEDULED:
                return next_ == PrimaryIdleClusterCycleStatus.COMPLETED or next_ == PrimaryIdleClusterCycleStatus.CANCELLED
            case PrimaryIdleClusterCycleStatus.IN_PROGRESS:
                return next_ == PrimaryIdleClusterCycleStatus.COMPLETED or next_ == PrimaryIdleClusterCycleStatus.CANCELLED
            case PrimaryIdleClusterCycleStatus.COMPLETED:
                return next_ == PrimaryIdleClusterCycleStatus.CANCELLED
        return False

    def move_to(self, next_: PrimaryIdleClusterCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary idle cluster cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.freshness_hours) - float(self.starts_at), 2)

    def copy(self) -> PrimaryIdleClusterCycle:
        return PrimaryIdleClusterCycle(
            code=self.code,
            label=self.label,
            version=self.version,
            created_at=self.created_at,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            contact_email=self.contact_email,
            tags=self.tags,
            starts_at=self.starts_at,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_primary_idle_cluster_cycle(code: str, label: str) -> PrimaryIdleClusterCycle:
    """Starts a primary idle cluster cycle in status planned."""
    return PrimaryIdleClusterCycle(
        code=code,
        label=label,
        version=0,
        created_at=0,
        feature_name="",
        freshness_hours=0,
        contact_email="",
        tags=[],
        starts_at=0,
        unit="",
        status=PrimaryIdleClusterCycleStatus.PLANNED,
    )


class PrimaryIdleClusterCycleRule(Protocol):
    """A rule a primary idle cluster cycle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIdleClusterCycle) -> list[str]: ...


@dataclass
class PrimaryIdleClusterCycleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryIdleClusterCycle) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class PrimaryIdleClusterCycleRequiredContactEmailRule:
    message: str

    def check(self, item: PrimaryIdleClusterCycle) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryIdleClusterCycleCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryIdleClusterCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryIdleClusterCycleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PrimaryIdleClusterCycle) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PrimaryIdleClusterCycleContactEmailLengthRule:
    max_length: int

    def check(self, item: PrimaryIdleClusterCycle) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIdleClusterCycleRequiredFeatureNameRule:
    message: str

    def check(self, item: PrimaryIdleClusterCycle) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryIdleClusterCycleValidator:
    """Runs every rule of a primary idle cluster cycle."""

    rules: list[PrimaryIdleClusterCycleRule]

    def validate(self, item: PrimaryIdleClusterCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryIdleClusterCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIdleClusterCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_idle_cluster_cycle_validator() -> PrimaryIdleClusterCycleValidator:
    return PrimaryIdleClusterCycleValidator(
        rules=[PrimaryIdleClusterCycleFreshnessHoursRangeRule(min=16, max=1000), PrimaryIdleClusterCycleRequiredContactEmailRule(message="primary idle cluster cycle needs a value"), PrimaryIdleClusterCycleCodePrefixRule(prefix="Q"), PrimaryIdleClusterCycleTagsLimitRule(max_count=16, banned=[]), PrimaryIdleClusterCycleContactEmailLengthRule(max_length=1000), PrimaryIdleClusterCycleRequiredFeatureNameRule(message="primary idle cluster cycle needs a value")],
    )


class PrimaryIdleClusterCycleStore(Protocol):
    """Keeps primary idle cluster cycles by code."""

    def find(self, code: str) -> PrimaryIdleClusterCycle | None: ...

    def save(self, item: PrimaryIdleClusterCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryIdleClusterCycle]: ...


@dataclass
class MemoryPrimaryIdleClusterCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryIdleClusterCycle]
    order: list[str]

    def find(self, code: str) -> PrimaryIdleClusterCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryIdleClusterCycle) -> None:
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

    def list(self) -> list[PrimaryIdleClusterCycle]:
        out: list[PrimaryIdleClusterCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_idle_cluster_cycle_store() -> PrimaryIdleClusterCycleStore:
    return MemoryPrimaryIdleClusterCycleStore(items={}, order=[])


@dataclass
class CachedPrimaryIdleClusterCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryIdleClusterCycleStore
    entries: dict[str, PrimaryIdleClusterCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryIdleClusterCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryIdleClusterCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryIdleClusterCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryIdleClusterCycle]:
        return self.inner.list()


def new_cached_primary_idle_cluster_cycle_store(
    inner: MemoryPrimaryIdleClusterCycleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryIdleClusterCycleStore:
    return CachedPrimaryIdleClusterCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryIdleClusterCycleQuery:
    """Selects primary idle cluster cycles. Empty fields match all."""

    unit: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryIdleClusterCycle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryIdleClusterCycle]) -> list[PrimaryIdleClusterCycle]:
        matched: list[PrimaryIdleClusterCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_idle_cluster_cycles(
    store: PrimaryIdleClusterCycleStore,
    query: PrimaryIdleClusterCycleQuery,
) -> list[PrimaryIdleClusterCycle]:
    return query.apply(store.list())


@dataclass
class PrimaryIdleClusterCycleWorkflow:
    """Moves primary idle cluster cycles through their life cycle and keeps a journal of what it did."""

    store: PrimaryIdleClusterCycleStore
    validator: PrimaryIdleClusterCycleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryIdleClusterCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryIdleClusterCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_idle_cluster_cycle_workflow(
    store: PrimaryIdleClusterCycleStore,
    clock: Clock,
) -> PrimaryIdleClusterCycleWorkflow:
    return PrimaryIdleClusterCycleWorkflow(
        store=store,
        validator=default_primary_idle_cluster_cycle_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_idle_cluster_cycle_code(code: str) -> str:
    """Puts a primary idle cluster cycle code in its canonical PICC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PICC-"):
        return clean
    return f"PICC-{clean.replace(' ', '-')}"


def primary_idle_cluster_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90623.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90623.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_idle_cluster_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def primary_idle_cluster_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_regional_warehouse_credit_slots_for_cycle(
    items: list[RegionalWarehouseCreditSlot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_primary_idle_cluster_cycles_from_slot(
    items: list[RegionalWarehouseCreditSlot],
) -> list[PrimaryIdleClusterCycle]:
    out: list[PrimaryIdleClusterCycle] = []
    for item in items:
        derived = new_primary_idle_cluster_cycle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_primary_idle_cluster_cycle(item: PrimaryIdleClusterCycle) -> str:
    return classify_manual_warehouse_credit_window(item.adjusted_load())
