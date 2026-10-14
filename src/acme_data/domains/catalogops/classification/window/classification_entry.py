"""Classification entries: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.adjustment.domain_baseline import domain_baseline_bucket
from acme_data.domains.catalogops.domain.adjustment.domain_exception import DomainException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ClassificationEntryStatus(StrEnum):
    """Where a classification entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ClassificationEntry:
    """A classification entry. Its code is unique within a tenant."""

    code: str
    title: str
    starts_at: int
    attempts: int
    ceiling: float
    feature_name: str
    grace_days: int
    status: ClassificationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ClassificationEntryStatus) -> bool:
        match self.status:
            case ClassificationEntryStatus.DRAFT:
                match next_:
                    case ClassificationEntryStatus.PENDING | ClassificationEntryStatus.SUSPENDED:
                        return True
                return False
            case ClassificationEntryStatus.PENDING:
                return next_ == ClassificationEntryStatus.SUSPENDED or next_ == ClassificationEntryStatus.CLOSED
            case ClassificationEntryStatus.ACTIVE:
                match next_:
                    case ClassificationEntryStatus.SUSPENDED | ClassificationEntryStatus.CLOSED:
                        return True
                return False
            case ClassificationEntryStatus.SUSPENDED:
                match next_:
                    case ClassificationEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.starts_at) + float(self.grace_days), 2)

    def copy(self) -> ClassificationEntry:
        return ClassificationEntry(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            attempts=self.attempts,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_entry(code: str, title: str) -> ClassificationEntry:
    """Starts a classification entry in status draft."""
    return ClassificationEntry(
        code=code,
        title=title,
        starts_at=0,
        attempts=0,
        ceiling=0.0,
        feature_name="",
        grace_days=0,
        status=ClassificationEntryStatus.DRAFT,
    )


class ClassificationEntryRule(Protocol):
    """A rule a classification entry must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationEntry) -> list[str]: ...


@dataclass
class ClassificationEntryGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationEntry) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class ClassificationEntryTitleLengthRule:
    max_length: int

    def check(self, item: ClassificationEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ClassificationEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class ClassificationEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationEntry) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ClassificationEntryRequiredCodeRule:
    message: str

    def check(self, item: ClassificationEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationEntryValidator:
    """Runs every rule of a classification entry."""

    rules: list[ClassificationEntryRule]

    def validate(self, item: ClassificationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_entry_validator() -> ClassificationEntryValidator:
    return ClassificationEntryValidator(
        rules=[ClassificationEntryGraceDaysRangeRule(min=1000, max=3600), ClassificationEntryTitleLengthRule(max_length=80), ClassificationEntryAllowedTitleRule(allowed=["lenient", "pending"]), ClassificationEntryStartsAtRangeRule(min=1000, max=3600), ClassificationEntryRequiredCodeRule(message="classification entry needs a value")],
    )


class ClassificationEntryStore(Protocol):
    """Keeps classification entries by code."""

    def find(self, code: str) -> ClassificationEntry | None: ...

    def save(self, item: ClassificationEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationEntry]: ...


@dataclass
class MemoryClassificationEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationEntry]
    order: list[str]

    def find(self, code: str) -> ClassificationEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationEntry) -> None:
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

    def list(self) -> list[ClassificationEntry]:
        out: list[ClassificationEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_entry_store() -> ClassificationEntryStore:
    return MemoryClassificationEntryStore(items={}, order=[])


@dataclass
class CachedClassificationEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationEntryStore
    entries: dict[str, ClassificationEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationEntry]:
        return self.inner.list()


def new_cached_classification_entry_store(
    inner: MemoryClassificationEntryStore,
    ttl: int,
    clock: Clock,
) -> ClassificationEntryStore:
    return CachedClassificationEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationEntryQuery:
    """Selects classification entries. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationEntry]) -> list[ClassificationEntry]:
        matched: list[ClassificationEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_entries(
    store: ClassificationEntryStore,
    query: ClassificationEntryQuery,
) -> list[ClassificationEntry]:
    return query.apply(store.list())


@dataclass
class ClassificationEntryWorkflow:
    """Moves classification entries through their life cycle and keeps a journal of what it did."""

    store: ClassificationEntryStore
    validator: ClassificationEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationEntryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationEntryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_classification_entry_workflow(store: ClassificationEntryStore, clock: Clock) -> ClassificationEntryWorkflow:
    return ClassificationEntryWorkflow(
        store=store,
        validator=default_classification_entry_validator(),
        clock=clock,
        journal=[],
    )


def probe_classification_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classification_entry_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classification_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_classification_entry_code(code: str) -> str:
    """Puts a classification entry code in its canonical CE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CE-"):
        return clean
    return f"CE-{clean.replace(' ', '-')}"


def summarize_domain_exceptions_for_entry(items: list[DomainException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_classification_entries_from_exception(items: list[DomainException]) -> list[ClassificationEntry]:
    out: list[ClassificationEntry] = []
    for item in items:
        derived = new_classification_entry(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_classification_entry(item: ClassificationEntry) -> str:
    return domain_baseline_bucket(item.weighted_value())
