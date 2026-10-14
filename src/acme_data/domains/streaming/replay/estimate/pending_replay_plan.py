"""Pending replay plans: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class PendingReplayPlanStatus(StrEnum):
    """Where a pending replay plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingReplayPlan:
    """A pending replay plan as the replay team keeps it."""

    code: str
    label: str
    sequence: int
    attempts: int
    null_ratio: float
    batch_size: int
    status: PendingReplayPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingReplayPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingReplayPlanStatus) -> bool:
        match self.status:
            case PendingReplayPlanStatus.PROPOSED:
                return next_ == PendingReplayPlanStatus.APPROVED or next_ == PendingReplayPlanStatus.REJECTED
            case PendingReplayPlanStatus.APPROVED:
                return next_ == PendingReplayPlanStatus.WITHDRAWN
            case PendingReplayPlanStatus.REJECTED:
                return next_ == PendingReplayPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingReplayPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending replay plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(self.null_ratio + float(self.batch_size), 2)

    def copy(self) -> PendingReplayPlan:
        return PendingReplayPlan(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            attempts=self.attempts,
            null_ratio=self.null_ratio,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_replay_plan(code: str, label: str) -> PendingReplayPlan:
    """Starts a pending replay plan in status proposed."""
    return PendingReplayPlan(
        code=code,
        label=label,
        sequence=0,
        attempts=0,
        null_ratio=0.0,
        batch_size=0,
        status=PendingReplayPlanStatus.PROPOSED,
    )


class PendingReplayPlanRule(Protocol):
    """A rule a pending replay plan must pass. Check returns its problems, or none."""

    def check(self, item: PendingReplayPlan) -> list[str]: ...


@dataclass
class PendingReplayPlanAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PendingReplayPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class PendingReplayPlanCodeLengthRule:
    max_length: int

    def check(self, item: PendingReplayPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingReplayPlanLabelLengthRule:
    max_length: int

    def check(self, item: PendingReplayPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingReplayPlanAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PendingReplayPlan) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingReplayPlanValidator:
    """Runs every rule of a pending replay plan."""

    rules: list[PendingReplayPlanRule]

    def validate(self, item: PendingReplayPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingReplayPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingReplayPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_replay_plan_validator() -> PendingReplayPlanValidator:
    return PendingReplayPlanValidator(
        rules=[PendingReplayPlanAllowedLabelRule(allowed=["tiered", "default"]), PendingReplayPlanCodeLengthRule(max_length=86400), PendingReplayPlanLabelLengthRule(max_length=3600), PendingReplayPlanAttemptsRangeRule(min=32, max=120)],
    )


class PendingReplayPlanStore(Protocol):
    """Keeps pending replay plans by code."""

    def find(self, code: str) -> PendingReplayPlan | None: ...

    def save(self, item: PendingReplayPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingReplayPlan]: ...


@dataclass
class MemoryPendingReplayPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingReplayPlan]
    order: list[str]

    def find(self, code: str) -> PendingReplayPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingReplayPlan) -> None:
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

    def list(self) -> list[PendingReplayPlan]:
        out: list[PendingReplayPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_replay_plan_store() -> PendingReplayPlanStore:
    return MemoryPendingReplayPlanStore(items={}, order=[])


@dataclass
class CachedPendingReplayPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingReplayPlanStore
    entries: dict[str, PendingReplayPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingReplayPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingReplayPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingReplayPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingReplayPlan]:
        return self.inner.list()


def new_cached_pending_replay_plan_store(
    inner: MemoryPendingReplayPlanStore,
    ttl: int,
    clock: Clock,
) -> PendingReplayPlanStore:
    return CachedPendingReplayPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PendingReplayPlanQuery:
    """Selects pending replay plans. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingReplayPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingReplayPlan]) -> list[PendingReplayPlan]:
        matched: list[PendingReplayPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_replay_plans(
    store: PendingReplayPlanStore,
    query: PendingReplayPlanQuery,
) -> list[PendingReplayPlan]:
    return query.apply(store.list())


def pending_replay_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_replay_plan_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_pending_replay_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_replay_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61475.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61475.0:
            break
        spent += amount
        accepted += 1
    return accepted
