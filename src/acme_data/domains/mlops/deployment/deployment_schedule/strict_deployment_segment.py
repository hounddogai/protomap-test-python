"""Strict deployment segments: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.legacy_rollback_draft.batched_rollback_draft import BatchedRollbackDraft
from acme_data.domains.mlops.rollback.legacy_rollback_draft.default_rollback_snapshot import (
    default_rollback_snapshot_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictDeploymentSegmentStatus(StrEnum):
    """Where a strict deployment segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictDeploymentSegment:
    """A strict deployment segment. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    created_at: int
    expires_at: int
    currency: str
    priority: int
    partition: str
    phone: str
    status: StrictDeploymentSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDeploymentSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictDeploymentSegmentStatus) -> bool:
        match self.status:
            case StrictDeploymentSegmentStatus.PLANNED:
                match next_:
                    case StrictDeploymentSegmentStatus.IN_PROGRESS:
                        return True
                return False
            case StrictDeploymentSegmentStatus.SCHEDULED:
                match next_:
                    case StrictDeploymentSegmentStatus.IN_PROGRESS:
                        return True
                return False
            case StrictDeploymentSegmentStatus.IN_PROGRESS:
                return next_ == StrictDeploymentSegmentStatus.COMPLETED or next_ == StrictDeploymentSegmentStatus.CANCELLED
            case StrictDeploymentSegmentStatus.COMPLETED:
                return next_ == StrictDeploymentSegmentStatus.CANCELLED
        return False

    def move_to(self, next_: StrictDeploymentSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict deployment segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'strict deployment segment'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.priority) * float(self.expires_at), 2)

    def copy(self) -> StrictDeploymentSegment:
        return StrictDeploymentSegment(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            created_at=self.created_at,
            expires_at=self.expires_at,
            currency=self.currency,
            priority=self.priority,
            partition=self.partition,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_deployment_segment(code: str, title: str) -> StrictDeploymentSegment:
    """Starts a strict deployment segment in status planned."""
    return StrictDeploymentSegment(
        code=code,
        title=title,
        accuracy=0.0,
        created_at=0,
        expires_at=0,
        currency="",
        priority=0,
        partition="",
        phone="",
        status=StrictDeploymentSegmentStatus.PLANNED,
    )


class StrictDeploymentSegmentRule(Protocol):
    """A rule a strict deployment segment must pass. Check returns its problems, or none."""

    def check(self, item: StrictDeploymentSegment) -> list[str]: ...


@dataclass
class StrictDeploymentSegmentAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: StrictDeploymentSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is not allowed"]
        return []


@dataclass
class StrictDeploymentSegmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictDeploymentSegment) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class StrictDeploymentSegmentCodePrefixRule:
    prefix: str

    def check(self, item: StrictDeploymentSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDeploymentSegmentTitleLengthRule:
    max_length: int

    def check(self, item: StrictDeploymentSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeploymentSegmentRequiredCurrencyRule:
    message: str

    def check(self, item: StrictDeploymentSegment) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictDeploymentSegmentCurrencyLengthRule:
    max_length: int

    def check(self, item: StrictDeploymentSegment) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDeploymentSegmentValidator:
    """Runs every rule of a strict deployment segment."""

    rules: list[StrictDeploymentSegmentRule]

    def validate(self, item: StrictDeploymentSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictDeploymentSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDeploymentSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_deployment_segment_validator() -> StrictDeploymentSegmentValidator:
    return StrictDeploymentSegmentValidator(
        rules=[StrictDeploymentSegmentAllowedCurrencyRule(allowed=["batched", "manual"]), StrictDeploymentSegmentExpiresAtRangeRule(min=80, max=1000), StrictDeploymentSegmentCodePrefixRule(prefix="Q"), StrictDeploymentSegmentTitleLengthRule(max_length=86400), StrictDeploymentSegmentRequiredCurrencyRule(message="strict deployment segment needs an entry"), StrictDeploymentSegmentCurrencyLengthRule(max_length=80)],
    )


class StrictDeploymentSegmentStore(Protocol):
    """Keeps strict deployment segments by code."""

    def find(self, code: str) -> StrictDeploymentSegment | None: ...

    def save(self, item: StrictDeploymentSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDeploymentSegment]: ...


@dataclass
class MemoryStrictDeploymentSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDeploymentSegment]
    order: list[str]

    def find(self, code: str) -> StrictDeploymentSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDeploymentSegment) -> None:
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

    def list(self) -> list[StrictDeploymentSegment]:
        out: list[StrictDeploymentSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_deployment_segment_store() -> StrictDeploymentSegmentStore:
    return MemoryStrictDeploymentSegmentStore(items={}, order=[])


@dataclass
class CachedStrictDeploymentSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDeploymentSegmentStore
    entries: dict[str, StrictDeploymentSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDeploymentSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDeploymentSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDeploymentSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDeploymentSegment]:
        return self.inner.list()


def new_cached_strict_deployment_segment_store(
    inner: MemoryStrictDeploymentSegmentStore,
    ttl: int,
    clock: Clock,
) -> StrictDeploymentSegmentStore:
    return CachedStrictDeploymentSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDeploymentSegmentQuery:
    """Selects strict deployment segments. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDeploymentSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDeploymentSegment]) -> list[StrictDeploymentSegment]:
        matched: list[StrictDeploymentSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_deployment_segments(
    store: StrictDeploymentSegmentStore,
    query: StrictDeploymentSegmentQuery,
) -> list[StrictDeploymentSegment]:
    return query.apply(store.list())


def strict_deployment_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50075.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50075.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_deployment_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-deployment-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_batched_rollback_drafts_for_segment(items: list[BatchedRollbackDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_strict_deployment_segments_from_draft(
    items: list[BatchedRollbackDraft],
) -> list[StrictDeploymentSegment]:
    out: list[StrictDeploymentSegment] = []
    for item in items:
        derived = new_strict_deployment_segment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_strict_deployment_segment(item: StrictDeploymentSegment) -> str:
    return default_rollback_snapshot_bucket(item.adjusted_total())
