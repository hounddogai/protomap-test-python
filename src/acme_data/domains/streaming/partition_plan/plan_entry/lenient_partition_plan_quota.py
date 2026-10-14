"""Lenient partition plan quotas: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LenientPartitionPlanQuotaStatus(StrEnum):
    """Where a lenient partition plan quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientPartitionPlanQuota:
    """A lenient partition plan quota as the partition plan team keeps it."""

    code: str
    label: str
    timezone: str
    created_at: int
    grace_days: int
    status: LenientPartitionPlanQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientPartitionPlanQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientPartitionPlanQuotaStatus) -> bool:
        match self.status:
            case LenientPartitionPlanQuotaStatus.DRAFT:
                return next_ == LenientPartitionPlanQuotaStatus.CLOSED
            case LenientPartitionPlanQuotaStatus.PENDING:
                return next_ == LenientPartitionPlanQuotaStatus.ACTIVE
            case LenientPartitionPlanQuotaStatus.ACTIVE:
                return next_ == LenientPartitionPlanQuotaStatus.SUSPENDED
            case LenientPartitionPlanQuotaStatus.SUSPENDED:
                return next_ == LenientPartitionPlanQuotaStatus.CLOSED
        return False

    def move_to(self, next_: LenientPartitionPlanQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient partition plan quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'lenient partition plan quota'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.grace_days) * float(self.created_at), 2)

    def copy(self) -> LenientPartitionPlanQuota:
        return LenientPartitionPlanQuota(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            created_at=self.created_at,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_partition_plan_quota(code: str, label: str) -> LenientPartitionPlanQuota:
    """Starts a lenient partition plan quota in status draft."""
    return LenientPartitionPlanQuota(
        code=code,
        label=label,
        timezone="",
        created_at=0,
        grace_days=0,
        status=LenientPartitionPlanQuotaStatus.DRAFT,
    )


class LenientPartitionPlanQuotaRule(Protocol):
    """A rule a lenient partition plan quota must pass. Check returns its problems, or none."""

    def check(self, item: LenientPartitionPlanQuota) -> list[str]: ...


@dataclass
class LenientPartitionPlanQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientPartitionPlanQuota) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientPartitionPlanQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientPartitionPlanQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class LenientPartitionPlanQuotaCodePrefixRule:
    prefix: str

    def check(self, item: LenientPartitionPlanQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientPartitionPlanQuotaTimezoneLengthRule:
    max_length: int

    def check(self, item: LenientPartitionPlanQuota) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientPartitionPlanQuotaValidator:
    """Runs every rule of a lenient partition plan quota."""

    rules: list[LenientPartitionPlanQuotaRule]

    def validate(self, item: LenientPartitionPlanQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientPartitionPlanQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientPartitionPlanQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_partition_plan_quota_validator() -> LenientPartitionPlanQuotaValidator:
    return LenientPartitionPlanQuotaValidator(
        rules=[LenientPartitionPlanQuotaGraceDaysRangeRule(min=16, max=86400), LenientPartitionPlanQuotaAllowedLabelRule(allowed=[]), LenientPartitionPlanQuotaCodePrefixRule(prefix="OPS"), LenientPartitionPlanQuotaTimezoneLengthRule(max_length=32)],
    )


class LenientPartitionPlanQuotaStore(Protocol):
    """Keeps lenient partition plan quotas by code."""

    def find(self, code: str) -> LenientPartitionPlanQuota | None: ...

    def save(self, item: LenientPartitionPlanQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientPartitionPlanQuota]: ...


@dataclass
class MemoryLenientPartitionPlanQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientPartitionPlanQuota]
    order: list[str]

    def find(self, code: str) -> LenientPartitionPlanQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientPartitionPlanQuota) -> None:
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

    def list(self) -> list[LenientPartitionPlanQuota]:
        out: list[LenientPartitionPlanQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_partition_plan_quota_store() -> LenientPartitionPlanQuotaStore:
    return MemoryLenientPartitionPlanQuotaStore(items={}, order=[])


@dataclass
class CachedLenientPartitionPlanQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientPartitionPlanQuotaStore
    entries: dict[str, LenientPartitionPlanQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientPartitionPlanQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientPartitionPlanQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientPartitionPlanQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientPartitionPlanQuota]:
        return self.inner.list()


def new_cached_lenient_partition_plan_quota_store(
    inner: MemoryLenientPartitionPlanQuotaStore,
    ttl: int,
    clock: Clock,
) -> LenientPartitionPlanQuotaStore:
    return CachedLenientPartitionPlanQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientPartitionPlanQuotaQuery:
    """Selects lenient partition plan quotas. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientPartitionPlanQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientPartitionPlanQuota]) -> list[LenientPartitionPlanQuota]:
        matched: list[LenientPartitionPlanQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_partition_plan_quotas(
    store: LenientPartitionPlanQuotaStore,
    query: LenientPartitionPlanQuotaQuery,
) -> list[LenientPartitionPlanQuota]:
    return query.apply(store.list())


def classify_lenient_partition_plan_quota(score: float) -> str:
    """Names the band a lenient partition plan quota score falls in."""
    if score < 2.6:
        return "low"
    if score < 2.8:
        return "medium"
    if score < 6.4:
        return "elevated"
    if score < 81.2:
        return "critical"
    return "ok"


def lenient_partition_plan_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def lenient_partition_plan_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
