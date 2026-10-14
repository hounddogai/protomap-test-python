"""Strict quarantine adjustments: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.claim.expectation_claim import (
    ExpectationClaim,
    normalize_expectation_claim_code,
)
from acme_data.domains.quality.profile.mapping.profile_mapping import profile_mapping_bucket
from acme_data.domains.quality.profile.mapping.profile_threshold import ProfileThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StrictQuarantineAdjustmentStatus(StrEnum):
    """Where a strict quarantine adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictQuarantineAdjustment:
    """The record of a strict quarantine adjustment and its current status."""

    code: str
    title: str
    pinned: bool
    attempts: int
    rate: float
    discount: float
    maximum: float
    created_at: int
    limit: int
    batch_size: int
    status: StrictQuarantineAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQuarantineAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictQuarantineAdjustmentStatus) -> bool:
        match self.status:
            case StrictQuarantineAdjustmentStatus.DRAFT:
                return next_ == StrictQuarantineAdjustmentStatus.PENDING
            case StrictQuarantineAdjustmentStatus.PENDING:
                return next_ == StrictQuarantineAdjustmentStatus.CLOSED
            case StrictQuarantineAdjustmentStatus.ACTIVE:
                match next_:
                    case StrictQuarantineAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case StrictQuarantineAdjustmentStatus.SUSPENDED:
                return next_ == StrictQuarantineAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: StrictQuarantineAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict quarantine adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.maximum - float(self.attempts), 2)

    def copy(self) -> StrictQuarantineAdjustment:
        return StrictQuarantineAdjustment(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            attempts=self.attempts,
            rate=self.rate,
            discount=self.discount,
            maximum=self.maximum,
            created_at=self.created_at,
            limit=self.limit,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_quarantine_adjustment(code: str, title: str) -> StrictQuarantineAdjustment:
    """Starts a strict quarantine adjustment in status draft."""
    return StrictQuarantineAdjustment(
        code=code,
        title=title,
        pinned=False,
        attempts=0,
        rate=0.0,
        discount=0.0,
        maximum=0.0,
        created_at=0,
        limit=0,
        batch_size=0,
        status=StrictQuarantineAdjustmentStatus.DRAFT,
    )


class StrictQuarantineAdjustmentRule(Protocol):
    """A rule a strict quarantine adjustment must pass. Check returns its problems, or none."""

    def check(self, item: StrictQuarantineAdjustment) -> list[str]: ...


@dataclass
class StrictQuarantineAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: StrictQuarantineAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQuarantineAdjustmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: StrictQuarantineAdjustment) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class StrictQuarantineAdjustmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: StrictQuarantineAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class StrictQuarantineAdjustmentPinnedGuardRule:
    limit: int

    def check(self, item: StrictQuarantineAdjustment) -> list[str]:
        if item.pinned and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StrictQuarantineAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: StrictQuarantineAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictQuarantineAdjustmentValidator:
    """Runs every rule of a strict quarantine adjustment."""

    rules: list[StrictQuarantineAdjustmentRule]

    def validate(self, item: StrictQuarantineAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictQuarantineAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQuarantineAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_quarantine_adjustment_validator() -> StrictQuarantineAdjustmentValidator:
    return StrictQuarantineAdjustmentValidator(
        rules=[StrictQuarantineAdjustmentTitleLengthRule(max_length=86400), StrictQuarantineAdjustmentMaximumRangeRule(min=8.4, max=693.5), StrictQuarantineAdjustmentAllowedTitleRule(allowed=["lenient"]), StrictQuarantineAdjustmentPinnedGuardRule(limit=32), StrictQuarantineAdjustmentCodePrefixRule(prefix="ACM")],
    )


class StrictQuarantineAdjustmentStore(Protocol):
    """Keeps strict quarantine adjustments by code."""

    def find(self, code: str) -> StrictQuarantineAdjustment | None: ...

    def save(self, item: StrictQuarantineAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictQuarantineAdjustment]: ...


@dataclass
class MemoryStrictQuarantineAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictQuarantineAdjustment]
    order: list[str]

    def find(self, code: str) -> StrictQuarantineAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictQuarantineAdjustment) -> None:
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

    def list(self) -> list[StrictQuarantineAdjustment]:
        out: list[StrictQuarantineAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_quarantine_adjustment_store() -> StrictQuarantineAdjustmentStore:
    return MemoryStrictQuarantineAdjustmentStore(items={}, order=[])


@dataclass
class CachedStrictQuarantineAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictQuarantineAdjustmentStore
    entries: dict[str, StrictQuarantineAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictQuarantineAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictQuarantineAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictQuarantineAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictQuarantineAdjustment]:
        return self.inner.list()


def new_cached_strict_quarantine_adjustment_store(
    inner: MemoryStrictQuarantineAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> StrictQuarantineAdjustmentStore:
    return CachedStrictQuarantineAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictQuarantineAdjustmentQuery:
    """Selects strict quarantine adjustments. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictQuarantineAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictQuarantineAdjustment]) -> list[StrictQuarantineAdjustment]:
        matched: list[StrictQuarantineAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_quarantine_adjustments(
    store: StrictQuarantineAdjustmentStore,
    query: StrictQuarantineAdjustmentQuery,
) -> list[StrictQuarantineAdjustment]:
    return query.apply(store.list())


@dataclass
class StrictQuarantineAdjustmentManager:
    """Moves strict quarantine adjustments through their life cycle and keeps a journal of what it did."""

    store: StrictQuarantineAdjustmentStore
    validator: StrictQuarantineAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict quarantine adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictQuarantineAdjustmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict quarantine adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictQuarantineAdjustmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_quarantine_adjustment_manager(
    store: StrictQuarantineAdjustmentStore,
    clock: Clock,
) -> StrictQuarantineAdjustmentManager:
    return StrictQuarantineAdjustmentManager(
        store=store,
        validator=default_strict_quarantine_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def merge_strict_quarantine_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_quarantine_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_profile_thresholds_for_adjustment(items: list[ProfileThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_strict_quarantine_adjustments_from_threshold(
    items: list[ProfileThreshold],
) -> list[StrictQuarantineAdjustment]:
    out: list[StrictQuarantineAdjustment] = []
    for item in items:
        derived = new_strict_quarantine_adjustment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_strict_quarantine_adjustment(item: StrictQuarantineAdjustment) -> str:
    return profile_mapping_bucket(item.adjusted_exposure())


def summarize_expectation_claims_for_adjustment(items: list[ExpectationClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_strict_quarantine_adjustments_from_claim(
    items: list[ExpectationClaim],
) -> list[StrictQuarantineAdjustment]:
    out: list[StrictQuarantineAdjustment] = []
    for item in items:
        derived = new_strict_quarantine_adjustment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_strict_quarantine_adjustment(item: StrictQuarantineAdjustment) -> str:
    return normalize_expectation_claim_code(item.code)
