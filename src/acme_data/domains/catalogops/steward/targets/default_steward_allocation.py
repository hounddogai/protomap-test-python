"""Default steward allocations: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.domain_segment.legacy_domain_snapshot import LegacyDomainSnapshot
from acme_data.domains.catalogops.domain.domain_segment.rolling_domain_adjustment import (
    normalize_rolling_domain_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class DefaultStewardAllocationStatus(StrEnum):
    """Where a default steward allocation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultStewardAllocation:
    """One default steward allocation, with what the planners need to act on it."""

    code: str
    label: str
    starts_at: int
    row_count: int
    partition: str
    status: DefaultStewardAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultStewardAllocationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultStewardAllocationStatus) -> bool:
        match self.status:
            case DefaultStewardAllocationStatus.DRAFT:
                match next_:
                    case DefaultStewardAllocationStatus.CLOSED:
                        return True
                return False
            case DefaultStewardAllocationStatus.PENDING:
                match next_:
                    case DefaultStewardAllocationStatus.ACTIVE | DefaultStewardAllocationStatus.SUSPENDED:
                        return True
                return False
            case DefaultStewardAllocationStatus.ACTIVE:
                match next_:
                    case DefaultStewardAllocationStatus.SUSPENDED | DefaultStewardAllocationStatus.CLOSED:
                        return True
                return False
            case DefaultStewardAllocationStatus.SUSPENDED:
                return next_ == DefaultStewardAllocationStatus.CLOSED
        return False

    def move_to(self, next_: DefaultStewardAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default steward allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default steward allocation'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.row_count) + float(self.starts_at), 2)

    def copy(self) -> DefaultStewardAllocation:
        return DefaultStewardAllocation(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            row_count=self.row_count,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_steward_allocation(code: str, label: str) -> DefaultStewardAllocation:
    """Starts a default steward allocation in status draft."""
    return DefaultStewardAllocation(
        code=code,
        label=label,
        starts_at=0,
        row_count=0,
        partition="",
        status=DefaultStewardAllocationStatus.DRAFT,
    )


class DefaultStewardAllocationRule(Protocol):
    """A rule a default steward allocation must pass. Check returns its problems, or none."""

    def check(self, item: DefaultStewardAllocation) -> list[str]: ...


@dataclass
class DefaultStewardAllocationPartitionLengthRule:
    max_length: int

    def check(self, item: DefaultStewardAllocation) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultStewardAllocationCodePrefixRule:
    prefix: str

    def check(self, item: DefaultStewardAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultStewardAllocationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: DefaultStewardAllocation) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class DefaultStewardAllocationValidator:
    """Runs every rule of a default steward allocation."""

    rules: list[DefaultStewardAllocationRule]

    def validate(self, item: DefaultStewardAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultStewardAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultStewardAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_steward_allocation_validator() -> DefaultStewardAllocationValidator:
    return DefaultStewardAllocationValidator(
        rules=[DefaultStewardAllocationPartitionLengthRule(max_length=32), DefaultStewardAllocationCodePrefixRule(prefix="ACM"), DefaultStewardAllocationRowCountRangeRule(min=16, max=64)],
    )


class DefaultStewardAllocationStore(Protocol):
    """Keeps default steward allocations by code."""

    def find(self, code: str) -> DefaultStewardAllocation | None: ...

    def save(self, item: DefaultStewardAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultStewardAllocation]: ...


@dataclass
class MemoryDefaultStewardAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultStewardAllocation]
    order: list[str]

    def find(self, code: str) -> DefaultStewardAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultStewardAllocation) -> None:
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

    def list(self) -> list[DefaultStewardAllocation]:
        out: list[DefaultStewardAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_steward_allocation_store() -> DefaultStewardAllocationStore:
    return MemoryDefaultStewardAllocationStore(items={}, order=[])


@dataclass
class CachedDefaultStewardAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultStewardAllocationStore
    entries: dict[str, DefaultStewardAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultStewardAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultStewardAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultStewardAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultStewardAllocation]:
        return self.inner.list()


def new_cached_default_steward_allocation_store(
    inner: MemoryDefaultStewardAllocationStore,
    ttl: int,
    clock: Clock,
) -> DefaultStewardAllocationStore:
    return CachedDefaultStewardAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultStewardAllocationQuery:
    """Selects default steward allocations. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultStewardAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultStewardAllocation]) -> list[DefaultStewardAllocation]:
        matched: list[DefaultStewardAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_steward_allocations(
    store: DefaultStewardAllocationStore,
    query: DefaultStewardAllocationQuery,
) -> list[DefaultStewardAllocation]:
    return query.apply(store.list())


class DefaultStewardAllocationFactor(Protocol):
    """One step of the default steward allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultStewardAllocation, value: float) -> float: ...


@dataclass
class LabelDefaultStewardAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultStewardAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultStewardAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultStewardAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultStewardAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultStewardAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultStewardAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultStewardAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultStewardAllocationEngine:
    """Runs the default steward allocation steps in order and keeps a trace of each."""

    steps: list[DefaultStewardAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultStewardAllocation) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultStewardAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_steward_allocation_engine() -> DefaultStewardAllocationEngine:
    return DefaultStewardAllocationEngine(
        steps=[LabelDefaultStewardAllocationAdjuster(factors={"central": 1.05}), TieredDefaultStewardAllocationAdjuster(bounds=[2430.0, 3725.0, 8643.0, 9031.0], rates=[1.0, 0.97, 1.03, 0.96]), CapDefaultStewardAllocationAdjuster(cap=13594.0), PercentDefaultStewardAllocationAdjuster(percent=14.3)],
        trace=[],
        floor=0.3,
        ceiling=88058.0,
    )


def classify_default_steward_allocation(score: float) -> str:
    """Names the band a default steward allocation score falls in."""
    if score < 16.6:
        return "high"
    if score < 28.6:
        return "low"
    if score < 54.3:
        return "medium"
    return "elevated"


def normalize_default_steward_allocation_code(code: str) -> str:
    """Puts a default steward allocation code in its canonical DSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSA-"):
        return clean
    return f"DSA-{clean.replace(' ', '-')}"


def summarize_legacy_domain_snapshots_for_allocation(items: list[LegacyDomainSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_default_steward_allocations_from_snapshot(
    items: list[LegacyDomainSnapshot],
) -> list[DefaultStewardAllocation]:
    out: list[DefaultStewardAllocation] = []
    for item in items:
        derived = new_default_steward_allocation(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_default_steward_allocation(item: DefaultStewardAllocation) -> str:
    return normalize_rolling_domain_adjustment_code(item.code)
