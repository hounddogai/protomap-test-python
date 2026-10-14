"""Pending consent digests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PendingConsentDigestStatus(StrEnum):
    """Where a pending consent digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingConsentDigest:
    """A pending consent digest. Its code is unique within a tenant."""

    code: str
    label: str
    name: str
    region: str
    drift: float
    ends_at: int
    score: float
    owner_team: str
    threshold: float
    capacity: int
    status: PendingConsentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsentDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingConsentDigestStatus) -> bool:
        match self.status:
            case PendingConsentDigestStatus.OPEN:
                match next_:
                    case PendingConsentDigestStatus.RESOLVED | PendingConsentDigestStatus.REOPENED:
                        return True
                return False
            case PendingConsentDigestStatus.IN_REVIEW:
                return next_ == PendingConsentDigestStatus.REOPENED or next_ == PendingConsentDigestStatus.ARCHIVED
            case PendingConsentDigestStatus.RESOLVED:
                match next_:
                    case PendingConsentDigestStatus.REOPENED:
                        return True
                return False
            case PendingConsentDigestStatus.REOPENED:
                match next_:
                    case PendingConsentDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingConsentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consent digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'pending consent digest'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) * self.drift, 2)

    def copy(self) -> PendingConsentDigest:
        return PendingConsentDigest(
            code=self.code,
            label=self.label,
            name=self.name,
            region=self.region,
            drift=self.drift,
            ends_at=self.ends_at,
            score=self.score,
            owner_team=self.owner_team,
            threshold=self.threshold,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_pending_consent_digest(code: str, label: str) -> PendingConsentDigest:
    """Starts a pending consent digest in status open."""
    return PendingConsentDigest(
        code=code,
        label=label,
        name="",
        region="",
        drift=0.0,
        ends_at=0,
        score=0.0,
        owner_team="",
        threshold=0.0,
        capacity=0,
        status=PendingConsentDigestStatus.OPEN,
    )


class PendingConsentDigestRule(Protocol):
    """A rule a pending consent digest must pass. Check returns its problems, or none."""

    def check(self, item: PendingConsentDigest) -> list[str]: ...


@dataclass
class PendingConsentDigestRegionLengthRule:
    max_length: int

    def check(self, item: PendingConsentDigest) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConsentDigestRequiredRegionRule:
    message: str

    def check(self, item: PendingConsentDigest) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentDigestRequiredLabelRule:
    message: str

    def check(self, item: PendingConsentDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentDigestCodeLengthRule:
    max_length: int

    def check(self, item: PendingConsentDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConsentDigestRequiredCodeRule:
    message: str

    def check(self, item: PendingConsentDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsentDigestValidator:
    """Runs every rule of a pending consent digest."""

    rules: list[PendingConsentDigestRule]

    def validate(self, item: PendingConsentDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingConsentDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConsentDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_consent_digest_validator() -> PendingConsentDigestValidator:
    return PendingConsentDigestValidator(
        rules=[PendingConsentDigestRegionLengthRule(max_length=86400), PendingConsentDigestRequiredRegionRule(message="pending consent digest needs this field"), PendingConsentDigestRequiredLabelRule(message="pending consent digest needs an entry"), PendingConsentDigestCodeLengthRule(max_length=255), PendingConsentDigestRequiredCodeRule(message="pending consent digest needs this field")],
    )


class PendingConsentDigestStore(Protocol):
    """Keeps pending consent digests by code."""

    def find(self, code: str) -> PendingConsentDigest | None: ...

    def save(self, item: PendingConsentDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsentDigest]: ...


@dataclass
class MemoryPendingConsentDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsentDigest]
    order: list[str]

    def find(self, code: str) -> PendingConsentDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsentDigest) -> None:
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

    def list(self) -> list[PendingConsentDigest]:
        out: list[PendingConsentDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consent_digest_store() -> PendingConsentDigestStore:
    return MemoryPendingConsentDigestStore(items={}, order=[])


@dataclass
class CachedPendingConsentDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsentDigestStore
    entries: dict[str, PendingConsentDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsentDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsentDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsentDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsentDigest]:
        return self.inner.list()


def new_cached_pending_consent_digest_store(
    inner: MemoryPendingConsentDigestStore,
    ttl: int,
    clock: Clock,
) -> PendingConsentDigestStore:
    return CachedPendingConsentDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsentDigestQuery:
    """Selects pending consent digests. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsentDigest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsentDigest]) -> list[PendingConsentDigest]:
        matched: list[PendingConsentDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consent_digests(
    store: PendingConsentDigestStore,
    query: PendingConsentDigestQuery,
) -> list[PendingConsentDigest]:
    return query.apply(store.list())


def merge_pending_consent_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_consent_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
