"""Primary replay variances: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryReplayVarianceStatus(StrEnum):
    """Where a primary replay variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryReplayVariance:
    """A primary replay variance. Its code is unique within a tenant."""

    code: str
    title: str
    expires_at: int
    phone: str
    null_ratio: float
    attempts: int
    status: PrimaryReplayVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryReplayVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryReplayVarianceStatus) -> bool:
        match self.status:
            case PrimaryReplayVarianceStatus.CREATED:
                match next_:
                    case PrimaryReplayVarianceStatus.PUBLISHED:
                        return True
                return False
            case PrimaryReplayVarianceStatus.VALIDATED:
                match next_:
                    case PrimaryReplayVarianceStatus.PUBLISHED:
                        return True
                return False
            case PrimaryReplayVarianceStatus.PUBLISHED:
                match next_:
                    case PrimaryReplayVarianceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryReplayVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary replay variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.attempts) * self.null_ratio, 2)

    def copy(self) -> PrimaryReplayVariance:
        return PrimaryReplayVariance(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            phone=self.phone,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_replay_variance(code: str, title: str) -> PrimaryReplayVariance:
    """Starts a primary replay variance in status created."""
    return PrimaryReplayVariance(
        code=code,
        title=title,
        expires_at=0,
        phone="",
        null_ratio=0.0,
        attempts=0,
        status=PrimaryReplayVarianceStatus.CREATED,
    )


class PrimaryReplayVarianceRule(Protocol):
    """A rule a primary replay variance must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryReplayVariance) -> list[str]: ...


@dataclass
class PrimaryReplayVarianceRequiredPhoneRule:
    message: str

    def check(self, item: PrimaryReplayVariance) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryReplayVarianceAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: PrimaryReplayVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is stale"]
        return []


@dataclass
class PrimaryReplayVarianceRequiredTitleRule:
    message: str

    def check(self, item: PrimaryReplayVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryReplayVarianceValidator:
    """Runs every rule of a primary replay variance."""

    rules: list[PrimaryReplayVarianceRule]

    def validate(self, item: PrimaryReplayVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryReplayVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryReplayVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_replay_variance_validator() -> PrimaryReplayVarianceValidator:
    return PrimaryReplayVarianceValidator(
        rules=[PrimaryReplayVarianceRequiredPhoneRule(message="primary replay variance needs this field"), PrimaryReplayVarianceAllowedPhoneRule(allowed=["capped"]), PrimaryReplayVarianceRequiredTitleRule(message="primary replay variance needs this field")],
    )


class PrimaryReplayVarianceStore(Protocol):
    """Keeps primary replay variances by code."""

    def find(self, code: str) -> PrimaryReplayVariance | None: ...

    def save(self, item: PrimaryReplayVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryReplayVariance]: ...


@dataclass
class MemoryPrimaryReplayVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryReplayVariance]
    order: list[str]

    def find(self, code: str) -> PrimaryReplayVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryReplayVariance) -> None:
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

    def list(self) -> list[PrimaryReplayVariance]:
        out: list[PrimaryReplayVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_replay_variance_store() -> PrimaryReplayVarianceStore:
    return MemoryPrimaryReplayVarianceStore(items={}, order=[])


@dataclass
class CachedPrimaryReplayVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryReplayVarianceStore
    entries: dict[str, PrimaryReplayVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryReplayVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryReplayVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryReplayVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryReplayVariance]:
        return self.inner.list()


def new_cached_primary_replay_variance_store(
    inner: MemoryPrimaryReplayVarianceStore,
    ttl: int,
    clock: Clock,
) -> PrimaryReplayVarianceStore:
    return CachedPrimaryReplayVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryReplayVarianceQuery:
    """Selects primary replay variances. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryReplayVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryReplayVariance]) -> list[PrimaryReplayVariance]:
        matched: list[PrimaryReplayVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_replay_variances(
    store: PrimaryReplayVarianceStore,
    query: PrimaryReplayVarianceQuery,
) -> list[PrimaryReplayVariance]:
    return query.apply(store.list())


def primary_replay_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def primary_replay_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_replay_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-replay-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
