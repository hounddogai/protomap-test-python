"""Capped profile cycles: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.audit.pending_quarantine_audit import (
    PendingQuarantineAudit,
    pending_quarantine_audit_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedProfileCycleStatus(StrEnum):
    """Where a capped profile cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedProfileCycle:
    """A capped profile cycle. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    weight: float
    capacity: int
    schema_version: int
    model_id: str
    status: CappedProfileCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedProfileCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedProfileCycleStatus) -> bool:
        match self.status:
            case CappedProfileCycleStatus.PLANNED:
                match next_:
                    case CappedProfileCycleStatus.IN_PROGRESS:
                        return True
                return False
            case CappedProfileCycleStatus.SCHEDULED:
                match next_:
                    case CappedProfileCycleStatus.COMPLETED:
                        return True
                return False
            case CappedProfileCycleStatus.IN_PROGRESS:
                return next_ == CappedProfileCycleStatus.COMPLETED
            case CappedProfileCycleStatus.COMPLETED:
                match next_:
                    case CappedProfileCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedProfileCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped profile cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_load(self) -> float:
        return round(self.null_ratio + float(self.schema_version), 2)

    def copy(self) -> CappedProfileCycle:
        return CappedProfileCycle(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            weight=self.weight,
            capacity=self.capacity,
            schema_version=self.schema_version,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_profile_cycle(code: str, name: str) -> CappedProfileCycle:
    """Starts a capped profile cycle in status planned."""
    return CappedProfileCycle(
        code=code,
        name=name,
        null_ratio=0.0,
        weight=0.0,
        capacity=0,
        schema_version=0,
        model_id="",
        status=CappedProfileCycleStatus.PLANNED,
    )


class CappedProfileCycleRule(Protocol):
    """A rule a capped profile cycle must pass. Check returns its problems, or none."""

    def check(self, item: CappedProfileCycle) -> list[str]: ...


@dataclass
class CappedProfileCycleWeightRangeRule:
    min: float
    max: float

    def check(self, item: CappedProfileCycle) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class CappedProfileCycleNameLengthRule:
    max_length: int

    def check(self, item: CappedProfileCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedProfileCycleModelIdLengthRule:
    max_length: int

    def check(self, item: CappedProfileCycle) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedProfileCycleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedProfileCycle) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedProfileCycleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CappedProfileCycle) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class CappedProfileCycleValidator:
    """Runs every rule of a capped profile cycle."""

    rules: list[CappedProfileCycleRule]

    def validate(self, item: CappedProfileCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedProfileCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedProfileCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_profile_cycle_validator() -> CappedProfileCycleValidator:
    return CappedProfileCycleValidator(
        rules=[CappedProfileCycleWeightRangeRule(min=1.0, max=2615.8), CappedProfileCycleNameLengthRule(max_length=255), CappedProfileCycleModelIdLengthRule(max_length=1000), CappedProfileCycleNullRatioRangeRule(min=5.4, max=931.5), CappedProfileCycleCapacityRangeRule(min=80, max=120)],
    )


class CappedProfileCycleStore(Protocol):
    """Keeps capped profile cycles by code."""

    def find(self, code: str) -> CappedProfileCycle | None: ...

    def save(self, item: CappedProfileCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedProfileCycle]: ...


@dataclass
class MemoryCappedProfileCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedProfileCycle]
    order: list[str]

    def find(self, code: str) -> CappedProfileCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedProfileCycle) -> None:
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

    def list(self) -> list[CappedProfileCycle]:
        out: list[CappedProfileCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_profile_cycle_store() -> CappedProfileCycleStore:
    return MemoryCappedProfileCycleStore(items={}, order=[])


@dataclass
class CachedCappedProfileCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedProfileCycleStore
    entries: dict[str, CappedProfileCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedProfileCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedProfileCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedProfileCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedProfileCycle]:
        return self.inner.list()


def new_cached_capped_profile_cycle_store(
    inner: MemoryCappedProfileCycleStore,
    ttl: int,
    clock: Clock,
) -> CappedProfileCycleStore:
    return CachedCappedProfileCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedProfileCycleQuery:
    """Selects capped profile cycles. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedProfileCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedProfileCycle]) -> list[CappedProfileCycle]:
        matched: list[CappedProfileCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_profile_cycles(
    store: CappedProfileCycleStore,
    query: CappedProfileCycleQuery,
) -> list[CappedProfileCycle]:
    return query.apply(store.list())


@dataclass
class CappedProfileCycleView:
    """How screens and exports show a capped profile cycle."""

    code: str
    name: str
    null_ratio_text: str
    weight: str
    capacity: str
    schema_version: str
    model_id_text: str
    status_label: str


def to_capped_profile_cycle_view(item: CappedProfileCycle) -> CappedProfileCycleView:
    return CappedProfileCycleView(
        code=item.code,
        name=item.name,
        null_ratio_text=format(item.null_ratio, ".2f"),
        weight=format(item.weight, ".2f"),
        capacity=str(item.capacity),
        schema_version=str(item.schema_version),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_capped_profile_cycle_views(items: list[CappedProfileCycle]) -> list[CappedProfileCycleView]:
    views: list[CappedProfileCycleView] = []
    for item in items:
        views.append(to_capped_profile_cycle_view(item))
    return views


def sum_capped_profile_cycle_view(view: CappedProfileCycleView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_weight = float(view.weight)
    parsed_capacity = int(view.capacity)
    return parsed_null_ratio + parsed_weight + float(parsed_capacity)


def capped_profile_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_profile_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_pending_quarantine_audits_for_cycle(items: list[PendingQuarantineAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_capped_profile_cycles_from_audit(items: list[PendingQuarantineAudit]) -> list[CappedProfileCycle]:
    out: list[CappedProfileCycle] = []
    for item in items:
        derived = new_capped_profile_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_capped_profile_cycle(item: CappedProfileCycle) -> float:
    return pending_quarantine_audit_weight(4, True)
