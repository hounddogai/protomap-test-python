"""Fallback view digests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackViewDigestStatus(StrEnum):
    """Where a fallback view digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackViewDigest:
    """The record of a fallback view digest and its current status."""

    code: str
    name: str
    channel: str
    batch_size: int
    created_at: int
    partition: str
    amount: float
    source: str
    pinned: bool
    sequence: int
    status: FallbackViewDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackViewDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackViewDigestStatus) -> bool:
        match self.status:
            case FallbackViewDigestStatus.DRAFT:
                return next_ == FallbackViewDigestStatus.CLOSED
            case FallbackViewDigestStatus.PENDING:
                match next_:
                    case FallbackViewDigestStatus.ACTIVE | FallbackViewDigestStatus.SUSPENDED:
                        return True
                return False
            case FallbackViewDigestStatus.ACTIVE:
                match next_:
                    case FallbackViewDigestStatus.SUSPENDED | FallbackViewDigestStatus.CLOSED:
                        return True
                return False
            case FallbackViewDigestStatus.SUSPENDED:
                match next_:
                    case FallbackViewDigestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackViewDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback view digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.sequence) * float(self.created_at), 2)

    def copy(self) -> FallbackViewDigest:
        return FallbackViewDigest(
            code=self.code,
            name=self.name,
            channel=self.channel,
            batch_size=self.batch_size,
            created_at=self.created_at,
            partition=self.partition,
            amount=self.amount,
            source=self.source,
            pinned=self.pinned,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_view_digest(code: str, name: str) -> FallbackViewDigest:
    """Starts a fallback view digest in status draft."""
    return FallbackViewDigest(
        code=code,
        name=name,
        channel="",
        batch_size=0,
        created_at=0,
        partition="",
        amount=0.0,
        source="",
        pinned=False,
        sequence=0,
        status=FallbackViewDigestStatus.DRAFT,
    )


class FallbackViewDigestRule(Protocol):
    """A rule a fallback view digest must pass. Check returns its problems, or none."""

    def check(self, item: FallbackViewDigest) -> list[str]: ...


@dataclass
class FallbackViewDigestCodePrefixRule:
    prefix: str

    def check(self, item: FallbackViewDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackViewDigestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: FallbackViewDigest) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackViewDigestPinnedGuardRule:
    limit: int

    def check(self, item: FallbackViewDigest) -> list[str]:
        if item.pinned and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while pinned"]
        return []


@dataclass
class FallbackViewDigestAllowedChannelRule:
    allowed: list[str]

    def check(self, item: FallbackViewDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is below minimum"]
        return []


@dataclass
class FallbackViewDigestNameLengthRule:
    max_length: int

    def check(self, item: FallbackViewDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackViewDigestValidator:
    """Runs every rule of a fallback view digest."""

    rules: list[FallbackViewDigestRule]

    def validate(self, item: FallbackViewDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackViewDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackViewDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_view_digest_validator() -> FallbackViewDigestValidator:
    return FallbackViewDigestValidator(
        rules=[FallbackViewDigestCodePrefixRule(prefix="REF"), FallbackViewDigestBatchSizeRangeRule(min=16, max=32), FallbackViewDigestPinnedGuardRule(limit=86400), FallbackViewDigestAllowedChannelRule(allowed=["weighted"]), FallbackViewDigestNameLengthRule(max_length=1000)],
    )


class FallbackViewDigestStore(Protocol):
    """Keeps fallback view digests by code."""

    def find(self, code: str) -> FallbackViewDigest | None: ...

    def save(self, item: FallbackViewDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackViewDigest]: ...


@dataclass
class MemoryFallbackViewDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackViewDigest]
    order: list[str]

    def find(self, code: str) -> FallbackViewDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackViewDigest) -> None:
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

    def list(self) -> list[FallbackViewDigest]:
        out: list[FallbackViewDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_view_digest_store() -> FallbackViewDigestStore:
    return MemoryFallbackViewDigestStore(items={}, order=[])


@dataclass
class CachedFallbackViewDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackViewDigestStore
    entries: dict[str, FallbackViewDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackViewDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackViewDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackViewDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackViewDigest]:
        return self.inner.list()


def new_cached_fallback_view_digest_store(
    inner: MemoryFallbackViewDigestStore,
    ttl: int,
    clock: Clock,
) -> FallbackViewDigestStore:
    return CachedFallbackViewDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackViewDigestQuery:
    """Selects fallback view digests. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackViewDigest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackViewDigest]) -> list[FallbackViewDigest]:
        matched: list[FallbackViewDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_view_digests(
    store: FallbackViewDigestStore,
    query: FallbackViewDigestQuery,
) -> list[FallbackViewDigest]:
    return query.apply(store.list())


def fallback_view_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81375.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81375.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_view_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
