"""Cell run profiles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunProfileStatus(StrEnum):
    """Where a cell run profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CellRunProfile:
    """The record of a cell run profile and its current status."""

    code: str
    label: str
    capacity: int
    row_count: int
    tags: list[str]
    partition: str
    reviewer: str
    discount: float
    channel: str
    created_at: int
    status: CellRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CellRunProfileStatus) -> bool:
        match self.status:
            case CellRunProfileStatus.PLANNED:
                match next_:
                    case CellRunProfileStatus.CANCELLED:
                        return True
                return False
            case CellRunProfileStatus.SCHEDULED:
                return next_ == CellRunProfileStatus.CANCELLED
            case CellRunProfileStatus.IN_PROGRESS:
                match next_:
                    case CellRunProfileStatus.CANCELLED:
                        return True
                return False
            case CellRunProfileStatus.COMPLETED:
                match next_:
                    case CellRunProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'cell run profile'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.discount - float(self.created_at), 2)

    def copy(self) -> CellRunProfile:
        return CellRunProfile(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            row_count=self.row_count,
            tags=self.tags,
            partition=self.partition,
            reviewer=self.reviewer,
            discount=self.discount,
            channel=self.channel,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cell_run_profile(code: str, label: str) -> CellRunProfile:
    """Starts a cell run profile in status planned."""
    return CellRunProfile(
        code=code,
        label=label,
        capacity=0,
        row_count=0,
        tags=[],
        partition="",
        reviewer="",
        discount=0.0,
        channel="",
        created_at=0,
        status=CellRunProfileStatus.PLANNED,
    )


class CellRunProfileRule(Protocol):
    """A rule a cell run profile must pass. Check returns its problems, or none."""

    def check(self, item: CellRunProfile) -> list[str]: ...


@dataclass
class CellRunProfileCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CellRunProfile) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunProfilePartitionLengthRule:
    max_length: int

    def check(self, item: CellRunProfile) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunProfileCodeLengthRule:
    max_length: int

    def check(self, item: CellRunProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunProfileTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: CellRunProfile) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class CellRunProfileRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CellRunProfile) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class CellRunProfileAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: CellRunProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is too long"]
        return []


@dataclass
class CellRunProfileValidator:
    """Runs every rule of a cell run profile."""

    rules: list[CellRunProfileRule]

    def validate(self, item: CellRunProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_profile_validator() -> CellRunProfileValidator:
    return CellRunProfileValidator(
        rules=[CellRunProfileCapacityRangeRule(min=32, max=255), CellRunProfilePartitionLengthRule(max_length=1000), CellRunProfileCodeLengthRule(max_length=1000), CellRunProfileTagsLimitRule(max_count=80, banned=["regional", "manual"]), CellRunProfileRowCountRangeRule(min=80, max=86400), CellRunProfileAllowedPartitionRule(allowed=[])],
    )


class CellRunProfileStore(Protocol):
    """Keeps cell run profiles by code."""

    def find(self, code: str) -> CellRunProfile | None: ...

    def save(self, item: CellRunProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunProfile]: ...


@dataclass
class MemoryCellRunProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunProfile]
    order: list[str]

    def find(self, code: str) -> CellRunProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunProfile) -> None:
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

    def list(self) -> list[CellRunProfile]:
        out: list[CellRunProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_profile_store() -> CellRunProfileStore:
    return MemoryCellRunProfileStore(items={}, order=[])


@dataclass
class CachedCellRunProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunProfileStore
    entries: dict[str, CellRunProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunProfile]:
        return self.inner.list()


def new_cached_cell_run_profile_store(
    inner: MemoryCellRunProfileStore,
    ttl: int,
    clock: Clock,
) -> CellRunProfileStore:
    return CachedCellRunProfileStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunProfileQuery:
    """Selects cell run profiles. Empty fields match all."""

    channel: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunProfile) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunProfile]) -> list[CellRunProfile]:
        matched: list[CellRunProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_profiles(store: CellRunProfileStore, query: CellRunProfileQuery) -> list[CellRunProfile]:
    return query.apply(store.list())


@dataclass
class CellRunProfileView:
    """How screens and exports show a cell run profile."""

    code: str
    label: str
    capacity: str
    row_count_text: str
    partition_text: str
    reviewer: str
    discount_text: str
    channel: str
    created_at: str
    status_label: str


def to_cell_run_profile_view(item: CellRunProfile) -> CellRunProfileView:
    return CellRunProfileView(
        code=item.code,
        label=item.label,
        capacity=str(item.capacity),
        row_count_text=str(item.row_count),
        partition_text=item.partition,
        reviewer=truncate(item.reviewer, 120),
        discount_text=format(item.discount, ".2f"),
        channel=item.channel,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_profile_views(items: list[CellRunProfile]) -> list[CellRunProfileView]:
    views: list[CellRunProfileView] = []
    for item in items:
        views.append(to_cell_run_profile_view(item))
    return views


def sum_cell_run_profile_view(view: CellRunProfileView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_row_count = int(view.row_count_text)
    parsed_discount = float(view.discount_text)
    return float(parsed_capacity) + float(parsed_row_count) + parsed_discount


@dataclass
class CellRunProfileCoordinator:
    """Moves cell run profiles through their life cycle and keeps a journal of what it did."""

    store: CellRunProfileStore
    validator: CellRunProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunProfileStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunProfileStatus.CANCELLED)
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


def new_cell_run_profile_coordinator(store: CellRunProfileStore, clock: Clock) -> CellRunProfileCoordinator:
    return CellRunProfileCoordinator(
        store=store,
        validator=default_cell_run_profile_validator(),
        clock=clock,
        journal=[],
    )


def cell_run_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3624.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3624.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_cell_run_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_cell_run_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
