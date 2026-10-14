"""Notebook entries: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class NotebookEntryStatus(StrEnum):
    """Where a notebook entry is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class NotebookEntry:
    """One notebook entry, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    checksum: str
    schema_version: int
    column: str
    batch_size: int
    status: NotebookEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookEntryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: NotebookEntryStatus) -> bool:
        match self.status:
            case NotebookEntryStatus.PLANNED:
                return next_ == NotebookEntryStatus.COMPLETED
            case NotebookEntryStatus.SCHEDULED:
                match next_:
                    case NotebookEntryStatus.IN_PROGRESS:
                        return True
                return False
            case NotebookEntryStatus.IN_PROGRESS:
                return next_ == NotebookEntryStatus.COMPLETED
            case NotebookEntryStatus.COMPLETED:
                match next_:
                    case NotebookEntryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.window_days) * float(self.schema_version), 2)

    def copy(self) -> NotebookEntry:
        return NotebookEntry(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            checksum=self.checksum,
            schema_version=self.schema_version,
            column=self.column,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_notebook_entry(code: str, name: str) -> NotebookEntry:
    """Starts a notebook entry in status planned."""
    return NotebookEntry(
        code=code,
        name=name,
        window_days=0,
        checksum="",
        schema_version=0,
        column="",
        batch_size=0,
        status=NotebookEntryStatus.PLANNED,
    )


class NotebookEntryRule(Protocol):
    """A rule a notebook entry must pass. Check returns its problems, or none."""

    def check(self, item: NotebookEntry) -> list[str]: ...


@dataclass
class NotebookEntryAllowedNameRule:
    allowed: list[str]

    def check(self, item: NotebookEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class NotebookEntryRequiredNameRule:
    message: str

    def check(self, item: NotebookEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookEntryCodeLengthRule:
    max_length: int

    def check(self, item: NotebookEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookEntryValidator:
    """Runs every rule of a notebook entry."""

    rules: list[NotebookEntryRule]

    def validate(self, item: NotebookEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_entry_validator() -> NotebookEntryValidator:
    return NotebookEntryValidator(
        rules=[NotebookEntryAllowedNameRule(allowed=["fallback"]), NotebookEntryRequiredNameRule(message="notebook entry needs an entry"), NotebookEntryCodeLengthRule(max_length=255)],
    )


class NotebookEntryStore(Protocol):
    """Keeps notebook entries by code."""

    def find(self, code: str) -> NotebookEntry | None: ...

    def save(self, item: NotebookEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookEntry]: ...


@dataclass
class MemoryNotebookEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookEntry]
    order: list[str]

    def find(self, code: str) -> NotebookEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookEntry) -> None:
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

    def list(self) -> list[NotebookEntry]:
        out: list[NotebookEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_entry_store() -> NotebookEntryStore:
    return MemoryNotebookEntryStore(items={}, order=[])


@dataclass
class CachedNotebookEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookEntryStore
    entries: dict[str, NotebookEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookEntry]:
        return self.inner.list()


def new_cached_notebook_entry_store(inner: MemoryNotebookEntryStore, ttl: int, clock: Clock) -> NotebookEntryStore:
    return CachedNotebookEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookEntryQuery:
    """Selects notebook entries. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookEntry]) -> list[NotebookEntry]:
        matched: list[NotebookEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_entries(store: NotebookEntryStore, query: NotebookEntryQuery) -> list[NotebookEntry]:
    return query.apply(store.list())


def merge_notebook_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def notebook_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_notebook_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_notebook_entry_code(code: str) -> str:
    """Puts a notebook entry code in its canonical NE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NE-"):
        return clean
    return f"NE-{clean.replace(' ', '-')}"
