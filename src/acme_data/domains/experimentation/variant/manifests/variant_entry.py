"""Variant entries: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class VariantEntryStatus(StrEnum):
    """Where a variant entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class VariantEntry:
    """A variant entry as the variant team keeps it."""

    code: str
    name: str
    description: str
    attempts: int
    channel: str
    status: VariantEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: VariantEntryStatus) -> bool:
        match self.status:
            case VariantEntryStatus.NEW:
                return next_ == VariantEntryStatus.RUNNING or next_ == VariantEntryStatus.DONE
            case VariantEntryStatus.QUEUED:
                return next_ == VariantEntryStatus.FAILED
            case VariantEntryStatus.RUNNING:
                match next_:
                    case VariantEntryStatus.DONE | VariantEntryStatus.FAILED:
                        return True
                return False
            case VariantEntryStatus.DONE:
                return next_ == VariantEntryStatus.FAILED
        return False

    def move_to(self, next_: VariantEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> VariantEntry:
        return VariantEntry(
            code=self.code,
            name=self.name,
            description=self.description,
            attempts=self.attempts,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_variant_entry(code: str, name: str) -> VariantEntry:
    """Starts a variant entry in status new."""
    return VariantEntry(code=code, name=name, description="", attempts=0, channel="", status=VariantEntryStatus.NEW)


class VariantEntryRule(Protocol):
    """A rule a variant entry must pass. Check returns its problems, or none."""

    def check(self, item: VariantEntry) -> list[str]: ...


@dataclass
class VariantEntryRequiredNameRule:
    message: str

    def check(self, item: VariantEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantEntryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: VariantEntry) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class VariantEntryNameLengthRule:
    max_length: int

    def check(self, item: VariantEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantEntryChannelLengthRule:
    max_length: int

    def check(self, item: VariantEntry) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantEntryValidator:
    """Runs every rule of a variant entry."""

    rules: list[VariantEntryRule]

    def validate(self, item: VariantEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_entry_validator() -> VariantEntryValidator:
    return VariantEntryValidator(
        rules=[VariantEntryRequiredNameRule(message="variant entry needs a value"), VariantEntryAttemptsRangeRule(min=3600, max=86400), VariantEntryNameLengthRule(max_length=16), VariantEntryChannelLengthRule(max_length=255)],
    )


class VariantEntryStore(Protocol):
    """Keeps variant entries by code."""

    def find(self, code: str) -> VariantEntry | None: ...

    def save(self, item: VariantEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantEntry]: ...


@dataclass
class MemoryVariantEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantEntry]
    order: list[str]

    def find(self, code: str) -> VariantEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantEntry) -> None:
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

    def list(self) -> list[VariantEntry]:
        out: list[VariantEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_entry_store() -> VariantEntryStore:
    return MemoryVariantEntryStore(items={}, order=[])


@dataclass
class CachedVariantEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantEntryStore
    entries: dict[str, VariantEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantEntry]:
        return self.inner.list()


def new_cached_variant_entry_store(inner: MemoryVariantEntryStore, ttl: int, clock: Clock) -> VariantEntryStore:
    return CachedVariantEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantEntryQuery:
    """Selects variant entries. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantEntry) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantEntry]) -> list[VariantEntry]:
        matched: list[VariantEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_entries(store: VariantEntryStore, query: VariantEntryQuery) -> list[VariantEntry]:
    return query.apply(store.list())


@dataclass
class VariantEntryService:
    """Moves variant entries through their life cycle and keeps a journal of what it did."""

    store: VariantEntryStore
    validator: VariantEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_variant_entry_service(store: VariantEntryStore, clock: Clock) -> VariantEntryService:
    return VariantEntryService(store=store, validator=default_variant_entry_validator(), clock=clock, journal=[])


def variant_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27735.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27735.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_variant_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
