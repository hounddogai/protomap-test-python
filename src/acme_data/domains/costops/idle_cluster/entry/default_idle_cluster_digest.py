"""Default idle cluster digests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DefaultIdleClusterDigestStatus(StrEnum):
    """Where a default idle cluster digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultIdleClusterDigest:
    """A default idle cluster digest. Its code is unique within a tenant."""

    code: str
    title: str
    retries: int
    bytes_scanned: int
    name: str
    capacity: int
    duration_minutes: int
    sequence: int
    status: DefaultIdleClusterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultIdleClusterDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultIdleClusterDigestStatus) -> bool:
        match self.status:
            case DefaultIdleClusterDigestStatus.DRAFT:
                return next_ == DefaultIdleClusterDigestStatus.ACTIVE or next_ == DefaultIdleClusterDigestStatus.CLOSED
            case DefaultIdleClusterDigestStatus.PENDING:
                return next_ == DefaultIdleClusterDigestStatus.ACTIVE or next_ == DefaultIdleClusterDigestStatus.SUSPENDED
            case DefaultIdleClusterDigestStatus.ACTIVE:
                return next_ == DefaultIdleClusterDigestStatus.SUSPENDED
            case DefaultIdleClusterDigestStatus.SUSPENDED:
                match next_:
                    case DefaultIdleClusterDigestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultIdleClusterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default idle cluster digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.bytes_scanned) * float(self.duration_minutes), 2)

    def copy(self) -> DefaultIdleClusterDigest:
        return DefaultIdleClusterDigest(
            code=self.code,
            title=self.title,
            retries=self.retries,
            bytes_scanned=self.bytes_scanned,
            name=self.name,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_idle_cluster_digest(code: str, title: str) -> DefaultIdleClusterDigest:
    """Starts a default idle cluster digest in status draft."""
    return DefaultIdleClusterDigest(
        code=code,
        title=title,
        retries=0,
        bytes_scanned=0,
        name="",
        capacity=0,
        duration_minutes=0,
        sequence=0,
        status=DefaultIdleClusterDigestStatus.DRAFT,
    )


class DefaultIdleClusterDigestRule(Protocol):
    """A rule a default idle cluster digest must pass. Check returns its problems, or none."""

    def check(self, item: DefaultIdleClusterDigest) -> list[str]: ...


@dataclass
class DefaultIdleClusterDigestBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultIdleClusterDigest) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class DefaultIdleClusterDigestCodePrefixRule:
    prefix: str

    def check(self, item: DefaultIdleClusterDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultIdleClusterDigestAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultIdleClusterDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class DefaultIdleClusterDigestNameLengthRule:
    max_length: int

    def check(self, item: DefaultIdleClusterDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIdleClusterDigestRequiredTitleRule:
    message: str

    def check(self, item: DefaultIdleClusterDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultIdleClusterDigestValidator:
    """Runs every rule of a default idle cluster digest."""

    rules: list[DefaultIdleClusterDigestRule]

    def validate(self, item: DefaultIdleClusterDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultIdleClusterDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultIdleClusterDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_idle_cluster_digest_validator() -> DefaultIdleClusterDigestValidator:
    return DefaultIdleClusterDigestValidator(
        rules=[DefaultIdleClusterDigestBytesScannedRangeRule(min=16, max=3600), DefaultIdleClusterDigestCodePrefixRule(prefix="X"), DefaultIdleClusterDigestAllowedNameRule(allowed=["pending", "strict"]), DefaultIdleClusterDigestNameLengthRule(max_length=16), DefaultIdleClusterDigestRequiredTitleRule(message="default idle cluster digest needs a value")],
    )


class DefaultIdleClusterDigestStore(Protocol):
    """Keeps default idle cluster digests by code."""

    def find(self, code: str) -> DefaultIdleClusterDigest | None: ...

    def save(self, item: DefaultIdleClusterDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultIdleClusterDigest]: ...


@dataclass
class MemoryDefaultIdleClusterDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultIdleClusterDigest]
    order: list[str]

    def find(self, code: str) -> DefaultIdleClusterDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultIdleClusterDigest) -> None:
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

    def list(self) -> list[DefaultIdleClusterDigest]:
        out: list[DefaultIdleClusterDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_idle_cluster_digest_store() -> DefaultIdleClusterDigestStore:
    return MemoryDefaultIdleClusterDigestStore(items={}, order=[])


@dataclass
class CachedDefaultIdleClusterDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultIdleClusterDigestStore
    entries: dict[str, DefaultIdleClusterDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultIdleClusterDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultIdleClusterDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultIdleClusterDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultIdleClusterDigest]:
        return self.inner.list()


def new_cached_default_idle_cluster_digest_store(
    inner: MemoryDefaultIdleClusterDigestStore,
    ttl: int,
    clock: Clock,
) -> DefaultIdleClusterDigestStore:
    return CachedDefaultIdleClusterDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultIdleClusterDigestQuery:
    """Selects default idle cluster digests. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultIdleClusterDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultIdleClusterDigest]) -> list[DefaultIdleClusterDigest]:
        matched: list[DefaultIdleClusterDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_idle_cluster_digests(
    store: DefaultIdleClusterDigestStore,
    query: DefaultIdleClusterDigestQuery,
) -> list[DefaultIdleClusterDigest]:
    return query.apply(store.list())


def default_idle_cluster_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10450.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10450.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_idle_cluster_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_default_idle_cluster_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
