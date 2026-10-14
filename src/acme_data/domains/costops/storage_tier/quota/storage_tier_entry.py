"""Storage tier entries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StorageTierEntryStatus(StrEnum):
    """Where a storage tier entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StorageTierEntry:
    """One storage tier entry, with what the planners need to act on it."""

    code: str
    title: str
    column: str
    ends_at: int
    watermark: int
    status: StorageTierEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StorageTierEntryStatus) -> bool:
        match self.status:
            case StorageTierEntryStatus.IDLE:
                return next_ == StorageTierEntryStatus.READY or next_ == StorageTierEntryStatus.DRAINING
            case StorageTierEntryStatus.WARMING:
                match next_:
                    case StorageTierEntryStatus.DRAINING:
                        return True
                return False
            case StorageTierEntryStatus.READY:
                match next_:
                    case StorageTierEntryStatus.STOPPED:
                        return True
                return False
            case StorageTierEntryStatus.DRAINING:
                match next_:
                    case StorageTierEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.watermark) + float(self.ends_at), 2)

    def copy(self) -> StorageTierEntry:
        return StorageTierEntry(
            code=self.code,
            title=self.title,
            column=self.column,
            ends_at=self.ends_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_storage_tier_entry(code: str, title: str) -> StorageTierEntry:
    """Starts a storage tier entry in status idle."""
    return StorageTierEntry(
        code=code,
        title=title,
        column="",
        ends_at=0,
        watermark=0,
        status=StorageTierEntryStatus.IDLE,
    )


class StorageTierEntryRule(Protocol):
    """A rule a storage tier entry must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierEntry) -> list[str]: ...


@dataclass
class StorageTierEntryCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierEntryTitleLengthRule:
    max_length: int

    def check(self, item: StorageTierEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierEntryCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierEntryEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierEntry) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierEntryRequiredColumnRule:
    message: str

    def check(self, item: StorageTierEntry) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierEntryRequiredCodeRule:
    message: str

    def check(self, item: StorageTierEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierEntryValidator:
    """Runs every rule of a storage tier entry."""

    rules: list[StorageTierEntryRule]

    def validate(self, item: StorageTierEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_entry_validator() -> StorageTierEntryValidator:
    return StorageTierEntryValidator(
        rules=[StorageTierEntryCodeLengthRule(max_length=120), StorageTierEntryTitleLengthRule(max_length=86400), StorageTierEntryCodePrefixRule(prefix="X"), StorageTierEntryEndsAtRangeRule(min=64, max=3600), StorageTierEntryRequiredColumnRule(message="storage tier entry needs a value"), StorageTierEntryRequiredCodeRule(message="storage tier entry needs a value")],
    )


class StorageTierEntryStore(Protocol):
    """Keeps storage tier entries by code."""

    def find(self, code: str) -> StorageTierEntry | None: ...

    def save(self, item: StorageTierEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierEntry]: ...


@dataclass
class MemoryStorageTierEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierEntry]
    order: list[str]

    def find(self, code: str) -> StorageTierEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierEntry) -> None:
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

    def list(self) -> list[StorageTierEntry]:
        out: list[StorageTierEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_entry_store() -> StorageTierEntryStore:
    return MemoryStorageTierEntryStore(items={}, order=[])


@dataclass
class CachedStorageTierEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierEntryStore
    entries: dict[str, StorageTierEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierEntry]:
        return self.inner.list()


def new_cached_storage_tier_entry_store(
    inner: MemoryStorageTierEntryStore,
    ttl: int,
    clock: Clock,
) -> StorageTierEntryStore:
    return CachedStorageTierEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierEntryQuery:
    """Selects storage tier entries. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierEntry]) -> list[StorageTierEntry]:
        matched: list[StorageTierEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_entries(store: StorageTierEntryStore, query: StorageTierEntryQuery) -> list[StorageTierEntry]:
    return query.apply(store.list())


@dataclass
class StorageTierEntryView:
    """How screens and exports show a storage tier entry."""

    code_text: str
    title_text: str
    column: str
    ends_at_text: str
    watermark: str
    status_label: str


def to_storage_tier_entry_view(item: StorageTierEntry) -> StorageTierEntryView:
    return StorageTierEntryView(
        code_text=item.code,
        title_text=truncate(item.title, 120),
        column=truncate(item.column, 64),
        ends_at_text=str(item.ends_at),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_entry_views(items: list[StorageTierEntry]) -> list[StorageTierEntryView]:
    views: list[StorageTierEntryView] = []
    for item in items:
        views.append(to_storage_tier_entry_view(item))
    return views


def sum_storage_tier_entry_view(view: StorageTierEntryView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_ends_at) + float(parsed_watermark)


@dataclass
class StorageTierEntryWorkflow:
    """Moves storage tier entries through their life cycle and keeps a journal of what it did."""

    store: StorageTierEntryStore
    validator: StorageTierEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierEntryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierEntryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_storage_tier_entry_workflow(store: StorageTierEntryStore, clock: Clock) -> StorageTierEntryWorkflow:
    return StorageTierEntryWorkflow(
        store=store,
        validator=default_storage_tier_entry_validator(),
        clock=clock,
        journal=[],
    )


def storage_tier_entry_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_storage_tier_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_storage_tier_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
