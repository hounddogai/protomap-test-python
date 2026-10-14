"""Capped deployment cycles: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.quota.feature_view_allocation import (
    FeatureViewAllocation,
    feature_view_allocation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CappedDeploymentCycleStatus(StrEnum):
    """Where a capped deployment cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedDeploymentCycle:
    """A capped deployment cycle. Its code is unique within a tenant."""

    code: str
    title: str
    quantity: int
    phone: str
    threshold: float
    ceiling: float
    name: str
    currency: str
    status: CappedDeploymentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeploymentCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedDeploymentCycleStatus) -> bool:
        match self.status:
            case CappedDeploymentCycleStatus.DRAFT:
                return next_ == CappedDeploymentCycleStatus.ACTIVE
            case CappedDeploymentCycleStatus.PENDING:
                match next_:
                    case CappedDeploymentCycleStatus.CLOSED:
                        return True
                return False
            case CappedDeploymentCycleStatus.ACTIVE:
                match next_:
                    case CappedDeploymentCycleStatus.SUSPENDED:
                        return True
                return False
            case CappedDeploymentCycleStatus.SUSPENDED:
                match next_:
                    case CappedDeploymentCycleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedDeploymentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped deployment cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped deployment cycle'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.quantity) + self.threshold, 2)

    def copy(self) -> CappedDeploymentCycle:
        return CappedDeploymentCycle(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            phone=self.phone,
            threshold=self.threshold,
            ceiling=self.ceiling,
            name=self.name,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_deployment_cycle(code: str, title: str) -> CappedDeploymentCycle:
    """Starts a capped deployment cycle in status draft."""
    return CappedDeploymentCycle(
        code=code,
        title=title,
        quantity=0,
        phone="",
        threshold=0.0,
        ceiling=0.0,
        name="",
        currency="",
        status=CappedDeploymentCycleStatus.DRAFT,
    )


class CappedDeploymentCycleRule(Protocol):
    """A rule a capped deployment cycle must pass. Check returns its problems, or none."""

    def check(self, item: CappedDeploymentCycle) -> list[str]: ...


@dataclass
class CappedDeploymentCycleTitleLengthRule:
    max_length: int

    def check(self, item: CappedDeploymentCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeploymentCycleAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: CappedDeploymentCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is missing"]
        return []


@dataclass
class CappedDeploymentCycleRequiredPhoneRule:
    message: str

    def check(self, item: CappedDeploymentCycle) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeploymentCycleNameLengthRule:
    max_length: int

    def check(self, item: CappedDeploymentCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDeploymentCycleValidator:
    """Runs every rule of a capped deployment cycle."""

    rules: list[CappedDeploymentCycleRule]

    def validate(self, item: CappedDeploymentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedDeploymentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDeploymentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_deployment_cycle_validator() -> CappedDeploymentCycleValidator:
    return CappedDeploymentCycleValidator(
        rules=[CappedDeploymentCycleTitleLengthRule(max_length=16), CappedDeploymentCycleAllowedPhoneRule(allowed=[]), CappedDeploymentCycleRequiredPhoneRule(message="capped deployment cycle needs an entry"), CappedDeploymentCycleNameLengthRule(max_length=3600)],
    )


class CappedDeploymentCycleStore(Protocol):
    """Keeps capped deployment cycles by code."""

    def find(self, code: str) -> CappedDeploymentCycle | None: ...

    def save(self, item: CappedDeploymentCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDeploymentCycle]: ...


@dataclass
class MemoryCappedDeploymentCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDeploymentCycle]
    order: list[str]

    def find(self, code: str) -> CappedDeploymentCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDeploymentCycle) -> None:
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

    def list(self) -> list[CappedDeploymentCycle]:
        out: list[CappedDeploymentCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_deployment_cycle_store() -> CappedDeploymentCycleStore:
    return MemoryCappedDeploymentCycleStore(items={}, order=[])


@dataclass
class CachedCappedDeploymentCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDeploymentCycleStore
    entries: dict[str, CappedDeploymentCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDeploymentCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDeploymentCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDeploymentCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDeploymentCycle]:
        return self.inner.list()


def new_cached_capped_deployment_cycle_store(
    inner: MemoryCappedDeploymentCycleStore,
    ttl: int,
    clock: Clock,
) -> CappedDeploymentCycleStore:
    return CachedCappedDeploymentCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDeploymentCycleQuery:
    """Selects capped deployment cycles. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDeploymentCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDeploymentCycle]) -> list[CappedDeploymentCycle]:
        matched: list[CappedDeploymentCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_deployment_cycles(
    store: CappedDeploymentCycleStore,
    query: CappedDeploymentCycleQuery,
) -> list[CappedDeploymentCycle]:
    return query.apply(store.list())


@dataclass
class CappedDeploymentCycleView:
    """How screens and exports show a capped deployment cycle."""

    code_text: str
    title_text: str
    quantity: str
    phone: str
    threshold_text: str
    ceiling: str
    name: str
    currency_text: str
    status_label: str


def to_capped_deployment_cycle_view(item: CappedDeploymentCycle) -> CappedDeploymentCycleView:
    return CappedDeploymentCycleView(
        code_text=item.code,
        title_text=item.title,
        quantity=str(item.quantity),
        phone=truncate(item.phone, 80),
        threshold_text=format(item.threshold, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        name=item.name,
        currency_text=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_capped_deployment_cycle_views(items: list[CappedDeploymentCycle]) -> list[CappedDeploymentCycleView]:
    views: list[CappedDeploymentCycleView] = []
    for item in items:
        views.append(to_capped_deployment_cycle_view(item))
    return views


def sum_capped_deployment_cycle_view(view: CappedDeploymentCycleView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_threshold = float(view.threshold_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_quantity) + parsed_threshold + parsed_ceiling


def classify_capped_deployment_cycle(score: float) -> str:
    """Names the band a capped deployment cycle score falls in."""
    if score < 36.5:
        return "medium"
    if score < 43.0:
        return "minimal"
    if score < 64.1:
        return "watch"
    return "critical"


def merge_capped_deployment_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_deployment_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_deployment_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76928.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76928.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_feature_view_allocations_for_cycle(items: list[FeatureViewAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_deployment_cycles_from_allocation(
    items: list[FeatureViewAllocation],
) -> list[CappedDeploymentCycle]:
    out: list[CappedDeploymentCycle] = []
    for item in items:
        derived = new_capped_deployment_cycle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_capped_deployment_cycle(item: CappedDeploymentCycle) -> str:
    return feature_view_allocation_bucket(item.net_exposure())
