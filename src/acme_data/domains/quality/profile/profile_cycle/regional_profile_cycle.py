"""Regional profile cycles: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.allocation.incident_slot import IncidentSlot
from acme_data.domains.quality.incident.allocation.weighted_incident_estimate import (
    weighted_incident_estimate_weight,
)
from acme_data.domains.quality.profile.notice.lenient_profile_notice import classify_lenient_profile_notice
from acme_data.domains.quality.profile.notice.profile_preference import ProfilePreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class RegionalProfileCycleStatus(StrEnum):
    """Where a regional profile cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalProfileCycle:
    """A regional profile cycle as the profile team keeps it."""

    code: str
    title: str
    timezone: str
    active: bool
    label: str
    watermark: int
    source: str
    amount: float
    segment: str
    status: RegionalProfileCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalProfileCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalProfileCycleStatus) -> bool:
        match self.status:
            case RegionalProfileCycleStatus.NEW:
                return next_ == RegionalProfileCycleStatus.QUEUED
            case RegionalProfileCycleStatus.QUEUED:
                match next_:
                    case RegionalProfileCycleStatus.FAILED:
                        return True
                return False
            case RegionalProfileCycleStatus.RUNNING:
                return next_ == RegionalProfileCycleStatus.DONE or next_ == RegionalProfileCycleStatus.FAILED
            case RegionalProfileCycleStatus.DONE:
                return next_ == RegionalProfileCycleStatus.FAILED
        return False

    def move_to(self, next_: RegionalProfileCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional profile cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(self.amount - float(self.watermark), 2)

    def copy(self) -> RegionalProfileCycle:
        return RegionalProfileCycle(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            active=self.active,
            label=self.label,
            watermark=self.watermark,
            source=self.source,
            amount=self.amount,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_profile_cycle(code: str, title: str) -> RegionalProfileCycle:
    """Starts a regional profile cycle in status new."""
    return RegionalProfileCycle(
        code=code,
        title=title,
        timezone="",
        active=False,
        label="",
        watermark=0,
        source="",
        amount=0.0,
        segment="",
        status=RegionalProfileCycleStatus.NEW,
    )


class RegionalProfileCycleRule(Protocol):
    """A rule a regional profile cycle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalProfileCycle) -> list[str]: ...


@dataclass
class RegionalProfileCycleCodeLengthRule:
    max_length: int

    def check(self, item: RegionalProfileCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalProfileCycleAmountRangeRule:
    min: float
    max: float

    def check(self, item: RegionalProfileCycle) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class RegionalProfileCycleActiveGuardRule:
    limit: int

    def check(self, item: RegionalProfileCycle) -> list[str]:
        if item.active and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while active"]
        return []


@dataclass
class RegionalProfileCycleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RegionalProfileCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class RegionalProfileCycleLabelLengthRule:
    max_length: int

    def check(self, item: RegionalProfileCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalProfileCycleValidator:
    """Runs every rule of a regional profile cycle."""

    rules: list[RegionalProfileCycleRule]

    def validate(self, item: RegionalProfileCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalProfileCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalProfileCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_profile_cycle_validator() -> RegionalProfileCycleValidator:
    return RegionalProfileCycleValidator(
        rules=[RegionalProfileCycleCodeLengthRule(max_length=64), RegionalProfileCycleAmountRangeRule(min=1.2, max=1205.5), RegionalProfileCycleActiveGuardRule(limit=120), RegionalProfileCycleAllowedTitleRule(allowed=["fallback"]), RegionalProfileCycleLabelLengthRule(max_length=32)],
    )


class RegionalProfileCycleStore(Protocol):
    """Keeps regional profile cycles by code."""

    def find(self, code: str) -> RegionalProfileCycle | None: ...

    def save(self, item: RegionalProfileCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalProfileCycle]: ...


@dataclass
class MemoryRegionalProfileCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalProfileCycle]
    order: list[str]

    def find(self, code: str) -> RegionalProfileCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalProfileCycle) -> None:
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

    def list(self) -> list[RegionalProfileCycle]:
        out: list[RegionalProfileCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_profile_cycle_store() -> RegionalProfileCycleStore:
    return MemoryRegionalProfileCycleStore(items={}, order=[])


@dataclass
class CachedRegionalProfileCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalProfileCycleStore
    entries: dict[str, RegionalProfileCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalProfileCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalProfileCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalProfileCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalProfileCycle]:
        return self.inner.list()


def new_cached_regional_profile_cycle_store(
    inner: MemoryRegionalProfileCycleStore,
    ttl: int,
    clock: Clock,
) -> RegionalProfileCycleStore:
    return CachedRegionalProfileCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalProfileCycleQuery:
    """Selects regional profile cycles. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalProfileCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalProfileCycle]) -> list[RegionalProfileCycle]:
        matched: list[RegionalProfileCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_profile_cycles(
    store: RegionalProfileCycleStore,
    query: RegionalProfileCycleQuery,
) -> list[RegionalProfileCycle]:
    return query.apply(store.list())


def normalize_regional_profile_cycle_code(code: str) -> str:
    """Puts a regional profile cycle code in its canonical RPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPC-"):
        return clean
    return f"RPC-{clean.replace(' ', '-')}"


def regional_profile_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def regional_profile_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19480.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19480.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_profile_preferences_for_cycle(items: list[ProfilePreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_regional_profile_cycles_from_preference(items: list[ProfilePreference]) -> list[RegionalProfileCycle]:
    out: list[RegionalProfileCycle] = []
    for item in items:
        derived = new_regional_profile_cycle(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_regional_profile_cycle(item: RegionalProfileCycle) -> str:
    return classify_lenient_profile_notice(item.effective_load())


def summarize_incident_slots_for_cycle(items: list[IncidentSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_profile_cycles_from_slot(items: list[IncidentSlot]) -> list[RegionalProfileCycle]:
    out: list[RegionalProfileCycle] = []
    for item in items:
        derived = new_regional_profile_cycle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_regional_profile_cycle(item: RegionalProfileCycle) -> float:
    return weighted_incident_estimate_weight(2, True)
