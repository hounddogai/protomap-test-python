"""Domain digests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DomainDigestStatus(StrEnum):
    """Where a domain digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DomainDigest:
    """A domain digest as the domain team keeps it."""

    code: str
    title: str
    expires_at: int
    retries: int
    model_id: str
    category: str
    duration_minutes: int
    floor_value: float
    maximum: float
    country: str
    owner_id: str
    status: DomainDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DomainDigestStatus) -> bool:
        match self.status:
            case DomainDigestStatus.OPEN:
                return next_ == DomainDigestStatus.RESOLVED
            case DomainDigestStatus.IN_REVIEW:
                match next_:
                    case DomainDigestStatus.RESOLVED | DomainDigestStatus.ARCHIVED:
                        return True
                return False
            case DomainDigestStatus.RESOLVED:
                match next_:
                    case DomainDigestStatus.REOPENED | DomainDigestStatus.ARCHIVED:
                        return True
                return False
            case DomainDigestStatus.REOPENED:
                return next_ == DomainDigestStatus.ARCHIVED
        return False

    def move_to(self, next_: DomainDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_value(self) -> float:
        return round(float(self.duration_minutes) + float(self.retries), 2)

    def copy(self) -> DomainDigest:
        return DomainDigest(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            retries=self.retries,
            model_id=self.model_id,
            category=self.category,
            duration_minutes=self.duration_minutes,
            floor_value=self.floor_value,
            maximum=self.maximum,
            country=self.country,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_domain_digest(code: str, title: str) -> DomainDigest:
    """Starts a domain digest in status open."""
    return DomainDigest(
        code=code,
        title=title,
        expires_at=0,
        retries=0,
        model_id="",
        category="",
        duration_minutes=0,
        floor_value=0.0,
        maximum=0.0,
        country="",
        owner_id="",
        status=DomainDigestStatus.OPEN,
    )


class DomainDigestRule(Protocol):
    """A rule a domain digest must pass. Check returns its problems, or none."""

    def check(self, item: DomainDigest) -> list[str]: ...


@dataclass
class DomainDigestModelIdLengthRule:
    max_length: int

    def check(self, item: DomainDigest) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainDigestFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DomainDigest) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class DomainDigestCategoryLengthRule:
    max_length: int

    def check(self, item: DomainDigest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainDigestAllowedCountryRule:
    allowed: list[str]

    def check(self, item: DomainDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is stale"]
        return []


@dataclass
class DomainDigestRequiredModelIdRule:
    message: str

    def check(self, item: DomainDigest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainDigestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: DomainDigest) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class DomainDigestValidator:
    """Runs every rule of a domain digest."""

    rules: list[DomainDigestRule]

    def validate(self, item: DomainDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_digest_validator() -> DomainDigestValidator:
    return DomainDigestValidator(
        rules=[DomainDigestModelIdLengthRule(max_length=255), DomainDigestFloorValueRangeRule(min=0.9, max=3782.9), DomainDigestCategoryLengthRule(max_length=255), DomainDigestAllowedCountryRule(allowed=["legacy"]), DomainDigestRequiredModelIdRule(message="domain digest needs this field"), DomainDigestExpiresAtRangeRule(min=64, max=120)],
    )


class DomainDigestStore(Protocol):
    """Keeps domain digests by code."""

    def find(self, code: str) -> DomainDigest | None: ...

    def save(self, item: DomainDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainDigest]: ...


@dataclass
class MemoryDomainDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainDigest]
    order: list[str]

    def find(self, code: str) -> DomainDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainDigest) -> None:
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

    def list(self) -> list[DomainDigest]:
        out: list[DomainDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_digest_store() -> DomainDigestStore:
    return MemoryDomainDigestStore(items={}, order=[])


@dataclass
class CachedDomainDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainDigestStore
    entries: dict[str, DomainDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainDigest]:
        return self.inner.list()


def new_cached_domain_digest_store(inner: MemoryDomainDigestStore, ttl: int, clock: Clock) -> DomainDigestStore:
    return CachedDomainDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainDigestQuery:
    """Selects domain digests. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainDigest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainDigest]) -> list[DomainDigest]:
        matched: list[DomainDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_digests(store: DomainDigestStore, query: DomainDigestQuery) -> list[DomainDigest]:
    return query.apply(store.list())


@dataclass
class DomainDigestCoordinator:
    """Moves domain digests through their life cycle and keeps a journal of what it did."""

    store: DomainDigestStore
    validator: DomainDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_domain_digest_coordinator(store: DomainDigestStore, clock: Clock) -> DomainDigestCoordinator:
    return DomainDigestCoordinator(
        store=store,
        validator=default_domain_digest_validator(),
        clock=clock,
        journal=[],
    )


def domain_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_domain_digest(score: float) -> str:
    """Names the band a domain digest score falls in."""
    if score < 5.3:
        return "ok"
    if score < 12.0:
        return "watch"
    return "minimal"


def probe_domain_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
