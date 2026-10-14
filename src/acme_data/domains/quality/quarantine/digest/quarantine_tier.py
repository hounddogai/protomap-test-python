"""Quarantine tiers: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QuarantineTierStatus(StrEnum):
    """Where a quarantine tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QuarantineTier:
    """A quarantine tier as the quarantine team keeps it."""

    code: str
    name: str
    source: str
    expires_at: int
    quantity: int
    status: QuarantineTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QuarantineTierStatus) -> bool:
        match self.status:
            case QuarantineTierStatus.PROPOSED:
                match next_:
                    case QuarantineTierStatus.REJECTED:
                        return True
                return False
            case QuarantineTierStatus.APPROVED:
                return next_ == QuarantineTierStatus.REJECTED or next_ == QuarantineTierStatus.WITHDRAWN
            case QuarantineTierStatus.REJECTED:
                match next_:
                    case QuarantineTierStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) * float(self.expires_at), 2)

    def copy(self) -> QuarantineTier:
        return QuarantineTier(
            code=self.code,
            name=self.name,
            source=self.source,
            expires_at=self.expires_at,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_quarantine_tier(code: str, name: str) -> QuarantineTier:
    """Starts a quarantine tier in status proposed."""
    return QuarantineTier(
        code=code,
        name=name,
        source="",
        expires_at=0,
        quantity=0,
        status=QuarantineTierStatus.PROPOSED,
    )


class QuarantineTierRule(Protocol):
    """A rule a quarantine tier must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineTier) -> list[str]: ...


@dataclass
class QuarantineTierNameLengthRule:
    max_length: int

    def check(self, item: QuarantineTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineTierRequiredNameRule:
    message: str

    def check(self, item: QuarantineTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineTierExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineTier) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: QuarantineTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class QuarantineTierRequiredSourceRule:
    message: str

    def check(self, item: QuarantineTier) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineTierValidator:
    """Runs every rule of a quarantine tier."""

    rules: list[QuarantineTierRule]

    def validate(self, item: QuarantineTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_tier_validator() -> QuarantineTierValidator:
    return QuarantineTierValidator(
        rules=[QuarantineTierNameLengthRule(max_length=86400), QuarantineTierRequiredNameRule(message="quarantine tier needs an entry"), QuarantineTierExpiresAtRangeRule(min=64, max=255), QuarantineTierAllowedCodeRule(allowed=["legacy", "fallback"]), QuarantineTierRequiredSourceRule(message="quarantine tier needs an entry")],
    )


class QuarantineTierStore(Protocol):
    """Keeps quarantine tiers by code."""

    def find(self, code: str) -> QuarantineTier | None: ...

    def save(self, item: QuarantineTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QuarantineTier]: ...


@dataclass
class MemoryQuarantineTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QuarantineTier]
    order: list[str]

    def find(self, code: str) -> QuarantineTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QuarantineTier) -> None:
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

    def list(self) -> list[QuarantineTier]:
        out: list[QuarantineTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_quarantine_tier_store() -> QuarantineTierStore:
    return MemoryQuarantineTierStore(items={}, order=[])


@dataclass
class CachedQuarantineTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQuarantineTierStore
    entries: dict[str, QuarantineTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QuarantineTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QuarantineTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QuarantineTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QuarantineTier]:
        return self.inner.list()


def new_cached_quarantine_tier_store(
    inner: MemoryQuarantineTierStore,
    ttl: int,
    clock: Clock,
) -> QuarantineTierStore:
    return CachedQuarantineTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QuarantineTierQuery:
    """Selects quarantine tiers. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: QuarantineTier) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QuarantineTier]) -> list[QuarantineTier]:
        matched: list[QuarantineTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_quarantine_tiers(store: QuarantineTierStore, query: QuarantineTierQuery) -> list[QuarantineTier]:
    return query.apply(store.list())


@dataclass
class QuarantineTierService:
    """Moves quarantine tiers through their life cycle and keeps a journal of what it did."""

    store: QuarantineTierStore
    validator: QuarantineTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(QuarantineTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"quarantine tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QuarantineTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_quarantine_tier_service(store: QuarantineTierStore, clock: Clock) -> QuarantineTierService:
    return QuarantineTierService(
        store=store,
        validator=default_quarantine_tier_validator(),
        clock=clock,
        journal=[],
    )


def quarantine_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_quarantine_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
