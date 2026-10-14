"""Warehouse credit milestones: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class WarehouseCreditMilestoneStatus(StrEnum):
    """Where a warehouse credit milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WarehouseCreditMilestone:
    """A warehouse credit milestone. Its code is unique within a tenant."""

    code: str
    label: str
    sample_rate: float
    owner_team: str
    category: str
    starts_at: int
    region: str
    status: WarehouseCreditMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditMilestoneStatus) -> bool:
        match self.status:
            case WarehouseCreditMilestoneStatus.IDLE:
                return next_ == WarehouseCreditMilestoneStatus.READY or next_ == WarehouseCreditMilestoneStatus.STOPPED
            case WarehouseCreditMilestoneStatus.WARMING:
                match next_:
                    case WarehouseCreditMilestoneStatus.READY:
                        return True
                return False
            case WarehouseCreditMilestoneStatus.READY:
                return next_ == WarehouseCreditMilestoneStatus.DRAINING or next_ == WarehouseCreditMilestoneStatus.STOPPED
            case WarehouseCreditMilestoneStatus.DRAINING:
                return next_ == WarehouseCreditMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: WarehouseCreditMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.starts_at) + self.sample_rate, 2)

    def copy(self) -> WarehouseCreditMilestone:
        return WarehouseCreditMilestone(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            owner_team=self.owner_team,
            category=self.category,
            starts_at=self.starts_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_warehouse_credit_milestone(code: str, label: str) -> WarehouseCreditMilestone:
    """Starts a warehouse credit milestone in status idle."""
    return WarehouseCreditMilestone(
        code=code,
        label=label,
        sample_rate=0.0,
        owner_team="",
        category="",
        starts_at=0,
        region="",
        status=WarehouseCreditMilestoneStatus.IDLE,
    )


class WarehouseCreditMilestoneRule(Protocol):
    """A rule a warehouse credit milestone must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditMilestone) -> list[str]: ...


@dataclass
class WarehouseCreditMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditMilestoneRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditMilestoneRequiredCategoryRule:
    message: str

    def check(self, item: WarehouseCreditMilestone) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditMilestoneRequiredOwnerTeamRule:
    message: str

    def check(self, item: WarehouseCreditMilestone) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditMilestone) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditMilestoneValidator:
    """Runs every rule of a warehouse credit milestone."""

    rules: list[WarehouseCreditMilestoneRule]

    def validate(self, item: WarehouseCreditMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_milestone_validator() -> WarehouseCreditMilestoneValidator:
    return WarehouseCreditMilestoneValidator(
        rules=[WarehouseCreditMilestoneLabelLengthRule(max_length=80), WarehouseCreditMilestoneRequiredCodeRule(message="warehouse credit milestone needs a value"), WarehouseCreditMilestoneRequiredCategoryRule(message="warehouse credit milestone needs this field"), WarehouseCreditMilestoneRequiredOwnerTeamRule(message="warehouse credit milestone needs an entry"), WarehouseCreditMilestoneStartsAtRangeRule(min=16, max=120)],
    )


class WarehouseCreditMilestoneStore(Protocol):
    """Keeps warehouse credit milestones by code."""

    def find(self, code: str) -> WarehouseCreditMilestone | None: ...

    def save(self, item: WarehouseCreditMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditMilestone]: ...


@dataclass
class MemoryWarehouseCreditMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditMilestone]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditMilestone) -> None:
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

    def list(self) -> list[WarehouseCreditMilestone]:
        out: list[WarehouseCreditMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_milestone_store() -> WarehouseCreditMilestoneStore:
    return MemoryWarehouseCreditMilestoneStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditMilestoneStore
    entries: dict[str, WarehouseCreditMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditMilestone]:
        return self.inner.list()


def new_cached_warehouse_credit_milestone_store(
    inner: MemoryWarehouseCreditMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditMilestoneStore:
    return CachedWarehouseCreditMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditMilestoneQuery:
    """Selects warehouse credit milestones. Empty fields match all."""

    owner_team: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditMilestone) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditMilestone]) -> list[WarehouseCreditMilestone]:
        matched: list[WarehouseCreditMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_milestones(
    store: WarehouseCreditMilestoneStore,
    query: WarehouseCreditMilestoneQuery,
) -> list[WarehouseCreditMilestone]:
    return query.apply(store.list())


def warehouse_credit_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_warehouse_credit_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def warehouse_credit_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21389.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21389.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_warehouse_credit_milestone(score: float) -> str:
    """Names the band a warehouse credit milestone score falls in."""
    if score < 28.8:
        return "minimal"
    if score < 89.8:
        return "critical"
    return "elevated"
