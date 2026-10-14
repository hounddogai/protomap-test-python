"""Fallback throttle entries: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FallbackThrottleEntryStatus(StrEnum):
    """Where a fallback throttle entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackThrottleEntry:
    """One fallback throttle entry, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    ends_at: int
    job_id: str
    tags: list[str]
    watermark: int
    timezone: str
    sequence: int
    partition: str
    status: FallbackThrottleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackThrottleEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackThrottleEntryStatus) -> bool:
        match self.status:
            case FallbackThrottleEntryStatus.REQUESTED:
                return next_ == FallbackThrottleEntryStatus.GRANTED
            case FallbackThrottleEntryStatus.GRANTED:
                match next_:
                    case FallbackThrottleEntryStatus.REVOKED:
                        return True
                return False
            case FallbackThrottleEntryStatus.REVOKED:
                return next_ == FallbackThrottleEntryStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackThrottleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback throttle entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'fallback throttle entry'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.sequence) + float(self.ends_at), 2)

    def copy(self) -> FallbackThrottleEntry:
        return FallbackThrottleEntry(
            code=self.code,
            label=self.label,
            margin=self.margin,
            ends_at=self.ends_at,
            job_id=self.job_id,
            tags=self.tags,
            watermark=self.watermark,
            timezone=self.timezone,
            sequence=self.sequence,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_throttle_entry(code: str, label: str) -> FallbackThrottleEntry:
    """Starts a fallback throttle entry in status requested."""
    return FallbackThrottleEntry(
        code=code,
        label=label,
        margin=0.0,
        ends_at=0,
        job_id="",
        tags=[],
        watermark=0,
        timezone="",
        sequence=0,
        partition="",
        status=FallbackThrottleEntryStatus.REQUESTED,
    )


class FallbackThrottleEntryRule(Protocol):
    """A rule a fallback throttle entry must pass. Check returns its problems, or none."""

    def check(self, item: FallbackThrottleEntry) -> list[str]: ...


@dataclass
class FallbackThrottleEntryTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FallbackThrottleEntry) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FallbackThrottleEntryLabelLengthRule:
    max_length: int

    def check(self, item: FallbackThrottleEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackThrottleEntryWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: FallbackThrottleEntry) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class FallbackThrottleEntryRequiredCodeRule:
    message: str

    def check(self, item: FallbackThrottleEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackThrottleEntryAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: FallbackThrottleEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is missing"]
        return []


@dataclass
class FallbackThrottleEntryCodeLengthRule:
    max_length: int

    def check(self, item: FallbackThrottleEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackThrottleEntryValidator:
    """Runs every rule of a fallback throttle entry."""

    rules: list[FallbackThrottleEntryRule]

    def validate(self, item: FallbackThrottleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackThrottleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackThrottleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_throttle_entry_validator() -> FallbackThrottleEntryValidator:
    return FallbackThrottleEntryValidator(
        rules=[FallbackThrottleEntryTagsLimitRule(max_count=1000, banned=[]), FallbackThrottleEntryLabelLengthRule(max_length=120), FallbackThrottleEntryWatermarkRangeRule(min=1000, max=3600), FallbackThrottleEntryRequiredCodeRule(message="fallback throttle entry needs an entry"), FallbackThrottleEntryAllowedJobIdRule(allowed=["fallback", "legacy"]), FallbackThrottleEntryCodeLengthRule(max_length=1000)],
    )


class FallbackThrottleEntryStore(Protocol):
    """Keeps fallback throttle entries by code."""

    def find(self, code: str) -> FallbackThrottleEntry | None: ...

    def save(self, item: FallbackThrottleEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackThrottleEntry]: ...


@dataclass
class MemoryFallbackThrottleEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackThrottleEntry]
    order: list[str]

    def find(self, code: str) -> FallbackThrottleEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackThrottleEntry) -> None:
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

    def list(self) -> list[FallbackThrottleEntry]:
        out: list[FallbackThrottleEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_throttle_entry_store() -> FallbackThrottleEntryStore:
    return MemoryFallbackThrottleEntryStore(items={}, order=[])


@dataclass
class CachedFallbackThrottleEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackThrottleEntryStore
    entries: dict[str, FallbackThrottleEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackThrottleEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackThrottleEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackThrottleEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackThrottleEntry]:
        return self.inner.list()


def new_cached_fallback_throttle_entry_store(
    inner: MemoryFallbackThrottleEntryStore,
    ttl: int,
    clock: Clock,
) -> FallbackThrottleEntryStore:
    return CachedFallbackThrottleEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackThrottleEntryQuery:
    """Selects fallback throttle entries. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackThrottleEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackThrottleEntry]) -> list[FallbackThrottleEntry]:
        matched: list[FallbackThrottleEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_throttle_entries(
    store: FallbackThrottleEntryStore,
    query: FallbackThrottleEntryQuery,
) -> list[FallbackThrottleEntry]:
    return query.apply(store.list())


@dataclass
class FallbackThrottleEntryWorkflow:
    """Moves fallback throttle entries through their life cycle and keeps a journal of what it did."""

    store: FallbackThrottleEntryStore
    validator: FallbackThrottleEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback throttle entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackThrottleEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback throttle entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackThrottleEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_throttle_entry_workflow(
    store: FallbackThrottleEntryStore,
    clock: Clock,
) -> FallbackThrottleEntryWorkflow:
    return FallbackThrottleEntryWorkflow(
        store=store,
        validator=default_fallback_throttle_entry_validator(),
        clock=clock,
        journal=[],
    )


def classify_fallback_throttle_entry(score: float) -> str:
    """Names the band a fallback throttle entry score falls in."""
    if score < 76.8:
        return "elevated"
    if score < 77.6:
        return "critical"
    if score < 96.3:
        return "low"
    if score < 96.5:
        return "medium"
    return "watch"


def fallback_throttle_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
