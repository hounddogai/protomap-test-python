"""Check run segments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class CheckRunSegmentStatus(StrEnum):
    """Where a check run segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CheckRunSegment:
    """The record of a check run segment and its current status."""

    code: str
    title: str
    drift: float
    category: str
    expires_at: int
    maximum: float
    locale: str
    batch_size: int
    status: CheckRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunSegmentStatus) -> bool:
        match self.status:
            case CheckRunSegmentStatus.REQUESTED:
                match next_:
                    case CheckRunSegmentStatus.GRANTED | CheckRunSegmentStatus.EXPIRED:
                        return True
                return False
            case CheckRunSegmentStatus.GRANTED:
                match next_:
                    case CheckRunSegmentStatus.REVOKED | CheckRunSegmentStatus.EXPIRED:
                        return True
                return False
            case CheckRunSegmentStatus.REVOKED:
                match next_:
                    case CheckRunSegmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(float(self.expires_at) * self.drift, 2)

    def copy(self) -> CheckRunSegment:
        return CheckRunSegment(
            code=self.code,
            title=self.title,
            drift=self.drift,
            category=self.category,
            expires_at=self.expires_at,
            maximum=self.maximum,
            locale=self.locale,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_check_run_segment(code: str, title: str) -> CheckRunSegment:
    """Starts a check run segment in status requested."""
    return CheckRunSegment(
        code=code,
        title=title,
        drift=0.0,
        category="",
        expires_at=0,
        maximum=0.0,
        locale="",
        batch_size=0,
        status=CheckRunSegmentStatus.REQUESTED,
    )


class CheckRunSegmentRule(Protocol):
    """A rule a check run segment must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunSegment) -> list[str]: ...


@dataclass
class CheckRunSegmentCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunSegmentRequiredLocaleRule:
    message: str

    def check(self, item: CheckRunSegment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunSegmentRequiredTitleRule:
    message: str

    def check(self, item: CheckRunSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunSegmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: CheckRunSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class CheckRunSegmentTitleLengthRule:
    max_length: int

    def check(self, item: CheckRunSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunSegmentValidator:
    """Runs every rule of a check run segment."""

    rules: list[CheckRunSegmentRule]

    def validate(self, item: CheckRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_segment_validator() -> CheckRunSegmentValidator:
    return CheckRunSegmentValidator(
        rules=[CheckRunSegmentCodeLengthRule(max_length=16), CheckRunSegmentRequiredLocaleRule(message="check run segment needs an entry"), CheckRunSegmentRequiredTitleRule(message="check run segment needs this field"), CheckRunSegmentAllowedTitleRule(allowed=[]), CheckRunSegmentTitleLengthRule(max_length=32)],
    )


class CheckRunSegmentStore(Protocol):
    """Keeps check run segments by code."""

    def find(self, code: str) -> CheckRunSegment | None: ...

    def save(self, item: CheckRunSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunSegment]: ...


@dataclass
class MemoryCheckRunSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunSegment]
    order: list[str]

    def find(self, code: str) -> CheckRunSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunSegment) -> None:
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

    def list(self) -> list[CheckRunSegment]:
        out: list[CheckRunSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_segment_store() -> CheckRunSegmentStore:
    return MemoryCheckRunSegmentStore(items={}, order=[])


@dataclass
class CachedCheckRunSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunSegmentStore
    entries: dict[str, CheckRunSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunSegment]:
        return self.inner.list()


def new_cached_check_run_segment_store(
    inner: MemoryCheckRunSegmentStore,
    ttl: int,
    clock: Clock,
) -> CheckRunSegmentStore:
    return CachedCheckRunSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunSegmentQuery:
    """Selects check run segments. Empty fields match all."""

    category: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunSegment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunSegment]) -> list[CheckRunSegment]:
        matched: list[CheckRunSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_segments(store: CheckRunSegmentStore, query: CheckRunSegmentQuery) -> list[CheckRunSegment]:
    return query.apply(store.list())


@dataclass
class CheckRunSegmentService:
    """Moves check run segments through their life cycle and keeps a journal of what it did."""

    store: CheckRunSegmentStore
    validator: CheckRunSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunSegmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunSegmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_check_run_segment_service(store: CheckRunSegmentStore, clock: Clock) -> CheckRunSegmentService:
    return CheckRunSegmentService(
        store=store,
        validator=default_check_run_segment_validator(),
        clock=clock,
        journal=[],
    )


def check_run_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48629.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48629.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_check_run_segment(score: float) -> str:
    """Names the band a check run segment score falls in."""
    if score < 19.4:
        return "critical"
    if score < 56.8:
        return "minimal"
    if score < 63.3:
        return "elevated"
    if score < 76.6:
        return "low"
    return "watch"
