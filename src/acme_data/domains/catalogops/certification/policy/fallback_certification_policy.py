"""Fallback certification policies: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class FallbackCertificationPolicyStatus(StrEnum):
    """Where a fallback certification policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackCertificationPolicy:
    """The record of a fallback certification policy and its current status."""

    code: str
    name: str
    quantity: int
    owner_team: str
    row_count: int
    rate: float
    starts_at: int
    active: bool
    revision: int
    job_id: str
    sample_rate: float
    status: FallbackCertificationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackCertificationPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackCertificationPolicyStatus) -> bool:
        match self.status:
            case FallbackCertificationPolicyStatus.DRAFT:
                return next_ == FallbackCertificationPolicyStatus.ACTIVE
            case FallbackCertificationPolicyStatus.PENDING:
                match next_:
                    case FallbackCertificationPolicyStatus.ACTIVE:
                        return True
                return False
            case FallbackCertificationPolicyStatus.ACTIVE:
                match next_:
                    case FallbackCertificationPolicyStatus.SUSPENDED | FallbackCertificationPolicyStatus.CLOSED:
                        return True
                return False
            case FallbackCertificationPolicyStatus.SUSPENDED:
                match next_:
                    case FallbackCertificationPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackCertificationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback certification policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'fallback certification policy'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.rate * float(self.quantity), 2)

    def copy(self) -> FallbackCertificationPolicy:
        return FallbackCertificationPolicy(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            owner_team=self.owner_team,
            row_count=self.row_count,
            rate=self.rate,
            starts_at=self.starts_at,
            active=self.active,
            revision=self.revision,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_certification_policy(code: str, name: str) -> FallbackCertificationPolicy:
    """Starts a fallback certification policy in status draft."""
    return FallbackCertificationPolicy(
        code=code,
        name=name,
        quantity=0,
        owner_team="",
        row_count=0,
        rate=0.0,
        starts_at=0,
        active=False,
        revision=0,
        job_id="",
        sample_rate=0.0,
        status=FallbackCertificationPolicyStatus.DRAFT,
    )


class FallbackCertificationPolicyRule(Protocol):
    """A rule a fallback certification policy must pass. Check returns its problems, or none."""

    def check(self, item: FallbackCertificationPolicy) -> list[str]: ...


@dataclass
class FallbackCertificationPolicyAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackCertificationPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class FallbackCertificationPolicyQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCertificationPolicy) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCertificationPolicyStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCertificationPolicy) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCertificationPolicyRateRangeRule:
    min: float
    max: float

    def check(self, item: FallbackCertificationPolicy) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackCertificationPolicyRowCountRangeRule:
    min: int
    max: int

    def check(self, item: FallbackCertificationPolicy) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class FallbackCertificationPolicyOwnerTeamLengthRule:
    max_length: int

    def check(self, item: FallbackCertificationPolicy) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackCertificationPolicyValidator:
    """Runs every rule of a fallback certification policy."""

    rules: list[FallbackCertificationPolicyRule]

    def validate(self, item: FallbackCertificationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackCertificationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackCertificationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_certification_policy_validator() -> FallbackCertificationPolicyValidator:
    return FallbackCertificationPolicyValidator(
        rules=[FallbackCertificationPolicyAllowedCodeRule(allowed=["pending", "primary"]), FallbackCertificationPolicyQuantityRangeRule(min=16, max=64), FallbackCertificationPolicyStartsAtRangeRule(min=16, max=32), FallbackCertificationPolicyRateRangeRule(min=4.6, max=169.0), FallbackCertificationPolicyRowCountRangeRule(min=1000, max=3600), FallbackCertificationPolicyOwnerTeamLengthRule(max_length=255)],
    )


class FallbackCertificationPolicyStore(Protocol):
    """Keeps fallback certification policies by code."""

    def find(self, code: str) -> FallbackCertificationPolicy | None: ...

    def save(self, item: FallbackCertificationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackCertificationPolicy]: ...


@dataclass
class MemoryFallbackCertificationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackCertificationPolicy]
    order: list[str]

    def find(self, code: str) -> FallbackCertificationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackCertificationPolicy) -> None:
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

    def list(self) -> list[FallbackCertificationPolicy]:
        out: list[FallbackCertificationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_certification_policy_store() -> FallbackCertificationPolicyStore:
    return MemoryFallbackCertificationPolicyStore(items={}, order=[])


@dataclass
class CachedFallbackCertificationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackCertificationPolicyStore
    entries: dict[str, FallbackCertificationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackCertificationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackCertificationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackCertificationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackCertificationPolicy]:
        return self.inner.list()


def new_cached_fallback_certification_policy_store(
    inner: MemoryFallbackCertificationPolicyStore,
    ttl: int,
    clock: Clock,
) -> FallbackCertificationPolicyStore:
    return CachedFallbackCertificationPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackCertificationPolicyQuery:
    """Selects fallback certification policies. Empty fields match all."""

    owner_team: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackCertificationPolicy) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackCertificationPolicy]) -> list[FallbackCertificationPolicy]:
        matched: list[FallbackCertificationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_certification_policies(
    store: FallbackCertificationPolicyStore,
    query: FallbackCertificationPolicyQuery,
) -> list[FallbackCertificationPolicy]:
    return query.apply(store.list())


def normalize_fallback_certification_policy_code(code: str) -> str:
    """Puts a fallback certification policy code in its canonical FCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FCP-"):
        return clean
    return f"FCP-{clean.replace(' ', '-')}"


def fallback_certification_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_fallback_certification_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
