"""Manual chargeback tiers: the record, its validation rules, stores, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.cost_target.strict_query_cost_allocation import (
    strict_query_cost_allocation_weight,
)
from acme_data.domains.costops.query_cost.cost_target.tiered_query_cost_plan import TieredQueryCostPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class ManualChargebackTierStatus(StrEnum):
    """Where a manual chargeback tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualChargebackTier:
    """A manual chargeback tier. Its code is unique within a tenant."""

    code: str
    label: str
    grace_days: int
    freshness_hours: int
    title: str
    expires_at: int
    status: ManualChargebackTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualChargebackTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualChargebackTierStatus) -> bool:
        match self.status:
            case ManualChargebackTierStatus.PROPOSED:
                match next_:
                    case ManualChargebackTierStatus.APPROVED | ManualChargebackTierStatus.REJECTED:
                        return True
                return False
            case ManualChargebackTierStatus.APPROVED:
                return next_ == ManualChargebackTierStatus.REJECTED or next_ == ManualChargebackTierStatus.WITHDRAWN
            case ManualChargebackTierStatus.REJECTED:
                return next_ == ManualChargebackTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualChargebackTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual chargeback tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(float(self.expires_at) * float(self.freshness_hours), 2)

    def copy(self) -> ManualChargebackTier:
        return ManualChargebackTier(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            freshness_hours=self.freshness_hours,
            title=self.title,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_chargeback_tier(code: str, label: str) -> ManualChargebackTier:
    """Starts a manual chargeback tier in status proposed."""
    return ManualChargebackTier(
        code=code,
        label=label,
        grace_days=0,
        freshness_hours=0,
        title="",
        expires_at=0,
        status=ManualChargebackTierStatus.PROPOSED,
    )


class ManualChargebackTierRule(Protocol):
    """A rule a manual chargeback tier must pass. Check returns its problems, or none."""

    def check(self, item: ManualChargebackTier) -> list[str]: ...


@dataclass
class ManualChargebackTierRequiredTitleRule:
    message: str

    def check(self, item: ManualChargebackTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackTierRequiredCodeRule:
    message: str

    def check(self, item: ManualChargebackTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackTierLabelLengthRule:
    max_length: int

    def check(self, item: ManualChargebackTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualChargebackTierFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ManualChargebackTier) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ManualChargebackTierGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualChargebackTier) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualChargebackTierAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ManualChargebackTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class ManualChargebackTierValidator:
    """Runs every rule of a manual chargeback tier."""

    rules: list[ManualChargebackTierRule]

    def validate(self, item: ManualChargebackTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualChargebackTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualChargebackTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_chargeback_tier_validator() -> ManualChargebackTierValidator:
    return ManualChargebackTierValidator(
        rules=[ManualChargebackTierRequiredTitleRule(message="manual chargeback tier needs this field"), ManualChargebackTierRequiredCodeRule(message="manual chargeback tier needs an entry"), ManualChargebackTierLabelLengthRule(max_length=3600), ManualChargebackTierFreshnessHoursRangeRule(min=120, max=255), ManualChargebackTierGraceDaysRangeRule(min=16, max=1000), ManualChargebackTierAllowedLabelRule(allowed=["strict"])],
    )


class ManualChargebackTierStore(Protocol):
    """Keeps manual chargeback tiers by code."""

    def find(self, code: str) -> ManualChargebackTier | None: ...

    def save(self, item: ManualChargebackTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualChargebackTier]: ...


@dataclass
class MemoryManualChargebackTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualChargebackTier]
    order: list[str]

    def find(self, code: str) -> ManualChargebackTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualChargebackTier) -> None:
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

    def list(self) -> list[ManualChargebackTier]:
        out: list[ManualChargebackTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_chargeback_tier_store() -> ManualChargebackTierStore:
    return MemoryManualChargebackTierStore(items={}, order=[])


@dataclass
class CachedManualChargebackTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualChargebackTierStore
    entries: dict[str, ManualChargebackTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualChargebackTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualChargebackTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualChargebackTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualChargebackTier]:
        return self.inner.list()


def new_cached_manual_chargeback_tier_store(
    inner: MemoryManualChargebackTierStore,
    ttl: int,
    clock: Clock,
) -> ManualChargebackTierStore:
    return CachedManualChargebackTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualChargebackTierQuery:
    """Selects manual chargeback tiers. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualChargebackTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualChargebackTier]) -> list[ManualChargebackTier]:
        matched: list[ManualChargebackTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_chargeback_tiers(
    store: ManualChargebackTierStore,
    query: ManualChargebackTierQuery,
) -> list[ManualChargebackTier]:
    return query.apply(store.list())


class ManualChargebackTierAdjuster(Protocol):
    """One step of the manual chargeback tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualChargebackTier, value: float) -> float: ...


@dataclass
class TieredManualChargebackTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualChargebackTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualChargebackTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualChargebackTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualChargebackTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualChargebackTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualChargebackTierEngine:
    """Runs the manual chargeback tier steps in order and keeps a trace of each."""

    steps: list[ManualChargebackTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualChargebackTier) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualChargebackTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_chargeback_tier_engine() -> ManualChargebackTierEngine:
    return ManualChargebackTierEngine(
        steps=[TieredManualChargebackTierAdjuster(bounds=[3487.0, 9166.0, 9640.0], rates=[1.02, 1.01, 1.1]), PercentManualChargebackTierAdjuster(percent=13.9), CapManualChargebackTierAdjuster(cap=21501.0)],
        trace=[],
        floor=3.0,
        ceiling=62151.3,
    )


def normalize_manual_chargeback_tier_code(code: str) -> str:
    """Puts a manual chargeback tier code in its canonical MCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCT-"):
        return clean
    return f"MCT-{clean.replace(' ', '-')}"


def manual_chargeback_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_manual_chargeback_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_query_cost_plans_for_tier(items: list[TieredQueryCostPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_manual_chargeback_tiers_from_plan(items: list[TieredQueryCostPlan]) -> list[ManualChargebackTier]:
    out: list[ManualChargebackTier] = []
    for item in items:
        derived = new_manual_chargeback_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_manual_chargeback_tier(item: ManualChargebackTier) -> float:
    return strict_query_cost_allocation_weight(4, True)
