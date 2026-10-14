"""Storage tier reservations: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.assignment.budget_assignment import classify_budget_assignment
from acme_data.domains.costops.budget.assignment.regional_budget_quota import RegionalBudgetQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class StorageTierReservationStatus(StrEnum):
    """Where a storage tier reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StorageTierReservation:
    """One storage tier reservation, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    ends_at: int
    margin: float
    active: bool
    discount: float
    budget: float
    region: str
    batch_size: int
    partition: str
    status: StorageTierReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StorageTierReservationStatus) -> bool:
        match self.status:
            case StorageTierReservationStatus.DRAFT:
                match next_:
                    case StorageTierReservationStatus.PENDING | StorageTierReservationStatus.SUSPENDED:
                        return True
                return False
            case StorageTierReservationStatus.PENDING:
                return next_ == StorageTierReservationStatus.ACTIVE
            case StorageTierReservationStatus.ACTIVE:
                return next_ == StorageTierReservationStatus.CLOSED
            case StorageTierReservationStatus.SUSPENDED:
                return next_ == StorageTierReservationStatus.CLOSED
        return False

    def move_to(self, next_: StorageTierReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'storage tier reservation'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.batch_size) + self.discount, 2)

    def copy(self) -> StorageTierReservation:
        return StorageTierReservation(
            code=self.code,
            name=self.name,
            limit=self.limit,
            ends_at=self.ends_at,
            margin=self.margin,
            active=self.active,
            discount=self.discount,
            budget=self.budget,
            region=self.region,
            batch_size=self.batch_size,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_storage_tier_reservation(code: str, name: str) -> StorageTierReservation:
    """Starts a storage tier reservation in status draft."""
    return StorageTierReservation(
        code=code,
        name=name,
        limit=0,
        ends_at=0,
        margin=0.0,
        active=False,
        discount=0.0,
        budget=0.0,
        region="",
        batch_size=0,
        partition="",
        status=StorageTierReservationStatus.DRAFT,
    )


class StorageTierReservationRule(Protocol):
    """A rule a storage tier reservation must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierReservation) -> list[str]: ...


@dataclass
class StorageTierReservationRequiredNameRule:
    message: str

    def check(self, item: StorageTierReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierReservationMarginRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierReservation) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StorageTierReservationNameLengthRule:
    max_length: int

    def check(self, item: StorageTierReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierReservationAllowedRegionRule:
    allowed: list[str]

    def check(self, item: StorageTierReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is below minimum"]
        return []


@dataclass
class StorageTierReservationRegionLengthRule:
    max_length: int

    def check(self, item: StorageTierReservation) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierReservationDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierReservation) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierReservationValidator:
    """Runs every rule of a storage tier reservation."""

    rules: list[StorageTierReservationRule]

    def validate(self, item: StorageTierReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_reservation_validator() -> StorageTierReservationValidator:
    return StorageTierReservationValidator(
        rules=[StorageTierReservationRequiredNameRule(message="storage tier reservation needs this field"), StorageTierReservationMarginRangeRule(min=2.9, max=830.9), StorageTierReservationNameLengthRule(max_length=120), StorageTierReservationAllowedRegionRule(allowed=["weighted"]), StorageTierReservationRegionLengthRule(max_length=64), StorageTierReservationDiscountRangeRule(min=4.1, max=2578.0)],
    )


class StorageTierReservationStore(Protocol):
    """Keeps storage tier reservations by code."""

    def find(self, code: str) -> StorageTierReservation | None: ...

    def save(self, item: StorageTierReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierReservation]: ...


@dataclass
class MemoryStorageTierReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierReservation]
    order: list[str]

    def find(self, code: str) -> StorageTierReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierReservation) -> None:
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

    def list(self) -> list[StorageTierReservation]:
        out: list[StorageTierReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_reservation_store() -> StorageTierReservationStore:
    return MemoryStorageTierReservationStore(items={}, order=[])


@dataclass
class CachedStorageTierReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierReservationStore
    entries: dict[str, StorageTierReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierReservation]:
        return self.inner.list()


def new_cached_storage_tier_reservation_store(
    inner: MemoryStorageTierReservationStore,
    ttl: int,
    clock: Clock,
) -> StorageTierReservationStore:
    return CachedStorageTierReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierReservationQuery:
    """Selects storage tier reservations. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierReservation) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierReservation]) -> list[StorageTierReservation]:
        matched: list[StorageTierReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_reservations(
    store: StorageTierReservationStore,
    query: StorageTierReservationQuery,
) -> list[StorageTierReservation]:
    return query.apply(store.list())


@dataclass
class StorageTierReservationView:
    """How screens and exports show a storage tier reservation."""

    code: str
    name_text: str
    limit: str
    ends_at_text: str
    margin: str
    active: str
    discount_text: str
    budget: str
    region_text: str
    batch_size_text: str
    partition_text: str
    status_label: str


def to_storage_tier_reservation_view(item: StorageTierReservation) -> StorageTierReservationView:
    return StorageTierReservationView(
        code=item.code,
        name_text=item.name,
        limit=str(item.limit),
        ends_at_text=str(item.ends_at),
        margin=format(item.margin, ".2f"),
        active=f"{item.active}",
        discount_text=format(item.discount, ".2f"),
        budget=format(item.budget, ".2f"),
        region_text=item.region,
        batch_size_text=str(item.batch_size),
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_reservation_views(items: list[StorageTierReservation]) -> list[StorageTierReservationView]:
    views: list[StorageTierReservationView] = []
    for item in items:
        views.append(to_storage_tier_reservation_view(item))
    return views


def sum_storage_tier_reservation_view(view: StorageTierReservationView) -> float:
    parsed_limit = int(view.limit)
    parsed_ends_at = int(view.ends_at_text)
    parsed_margin = float(view.margin)
    return float(parsed_limit) + float(parsed_ends_at) + parsed_margin


@dataclass
class StorageTierReservationManager:
    """Moves storage tier reservations through their life cycle and keeps a journal of what it did."""

    store: StorageTierReservationStore
    validator: StorageTierReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierReservationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierReservationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_storage_tier_reservation_manager(
    store: StorageTierReservationStore,
    clock: Clock,
) -> StorageTierReservationManager:
    return StorageTierReservationManager(
        store=store,
        validator=default_storage_tier_reservation_validator(),
        clock=clock,
        journal=[],
    )


def storage_tier_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def storage_tier_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_budget_quotas_for_reservation(items: list[RegionalBudgetQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_storage_tier_reservations_from_quota(items: list[RegionalBudgetQuota]) -> list[StorageTierReservation]:
    out: list[StorageTierReservation] = []
    for item in items:
        derived = new_storage_tier_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_storage_tier_reservation(item: StorageTierReservation) -> str:
    return classify_budget_assignment(item.effective_volume())
