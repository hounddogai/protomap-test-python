"""Schema entries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SchemaEntryStatus(StrEnum):
    """Where a schema entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SchemaEntry:
    """A schema entry. Its code is unique within a tenant."""

    code: str
    title: str
    country: str
    phone: str
    pinned: bool
    label: str
    revision: int
    bytes_scanned: int
    attempts: int
    status: SchemaEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SchemaEntryStatus) -> bool:
        match self.status:
            case SchemaEntryStatus.IDLE:
                match next_:
                    case SchemaEntryStatus.DRAINING | SchemaEntryStatus.STOPPED:
                        return True
                return False
            case SchemaEntryStatus.WARMING:
                return next_ == SchemaEntryStatus.READY
            case SchemaEntryStatus.READY:
                return next_ == SchemaEntryStatus.DRAINING or next_ == SchemaEntryStatus.STOPPED
            case SchemaEntryStatus.DRAINING:
                return next_ == SchemaEntryStatus.STOPPED
        return False

    def move_to(self, next_: SchemaEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'schema entry'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.attempts) - float(self.revision), 2)

    def copy(self) -> SchemaEntry:
        return SchemaEntry(
            code=self.code,
            title=self.title,
            country=self.country,
            phone=self.phone,
            pinned=self.pinned,
            label=self.label,
            revision=self.revision,
            bytes_scanned=self.bytes_scanned,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_schema_entry(code: str, title: str) -> SchemaEntry:
    """Starts a schema entry in status idle."""
    return SchemaEntry(
        code=code,
        title=title,
        country="",
        phone="",
        pinned=False,
        label="",
        revision=0,
        bytes_scanned=0,
        attempts=0,
        status=SchemaEntryStatus.IDLE,
    )


class SchemaEntryRule(Protocol):
    """A rule a schema entry must pass. Check returns its problems, or none."""

    def check(self, item: SchemaEntry) -> list[str]: ...


@dataclass
class SchemaEntryPhoneLengthRule:
    max_length: int

    def check(self, item: SchemaEntry) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaEntryCountryLengthRule:
    max_length: int

    def check(self, item: SchemaEntry) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaEntryRequiredCodeRule:
    message: str

    def check(self, item: SchemaEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaEntryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: SchemaEntry) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class SchemaEntryRequiredPhoneRule:
    message: str

    def check(self, item: SchemaEntry) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaEntryValidator:
    """Runs every rule of a schema entry."""

    rules: list[SchemaEntryRule]

    def validate(self, item: SchemaEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_entry_validator() -> SchemaEntryValidator:
    return SchemaEntryValidator(
        rules=[SchemaEntryPhoneLengthRule(max_length=86400), SchemaEntryCountryLengthRule(max_length=1000), SchemaEntryRequiredCodeRule(message="schema entry needs an entry"), SchemaEntryBytesScannedRangeRule(min=64, max=1000), SchemaEntryRequiredPhoneRule(message="schema entry needs a value")],
    )


class SchemaEntryStore(Protocol):
    """Keeps schema entries by code."""

    def find(self, code: str) -> SchemaEntry | None: ...

    def save(self, item: SchemaEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaEntry]: ...


@dataclass
class MemorySchemaEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaEntry]
    order: list[str]

    def find(self, code: str) -> SchemaEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaEntry) -> None:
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

    def list(self) -> list[SchemaEntry]:
        out: list[SchemaEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_entry_store() -> SchemaEntryStore:
    return MemorySchemaEntryStore(items={}, order=[])


@dataclass
class CachedSchemaEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaEntryStore
    entries: dict[str, SchemaEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaEntry]:
        return self.inner.list()


def new_cached_schema_entry_store(inner: MemorySchemaEntryStore, ttl: int, clock: Clock) -> SchemaEntryStore:
    return CachedSchemaEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaEntryQuery:
    """Selects schema entries. Empty fields match all."""

    country: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaEntry) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaEntry]) -> list[SchemaEntry]:
        matched: list[SchemaEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_entries(store: SchemaEntryStore, query: SchemaEntryQuery) -> list[SchemaEntry]:
    return query.apply(store.list())


@dataclass
class SchemaEntryView:
    """How screens and exports show a schema entry."""

    code: str
    title_text: str
    country_text: str
    phone: str
    pinned: str
    label_text: str
    revision_text: str
    bytes_scanned: str
    attempts: str
    status_label: str


def to_schema_entry_view(item: SchemaEntry) -> SchemaEntryView:
    return SchemaEntryView(
        code=item.code,
        title_text=item.title,
        country_text=truncate(item.country, 80),
        phone=item.phone,
        pinned=f"{item.pinned}",
        label_text=item.label,
        revision_text=str(item.revision),
        bytes_scanned=str(item.bytes_scanned),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_schema_entry_views(items: list[SchemaEntry]) -> list[SchemaEntryView]:
    views: list[SchemaEntryView] = []
    for item in items:
        views.append(to_schema_entry_view(item))
    return views


def sum_schema_entry_view(view: SchemaEntryView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_attempts = int(view.attempts)
    return float(parsed_revision) + float(parsed_bytes_scanned) + float(parsed_attempts)


@dataclass
class SchemaEntryManager:
    """Moves schema entries through their life cycle and keeps a journal of what it did."""

    store: SchemaEntryStore
    validator: SchemaEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaEntryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaEntryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_schema_entry_manager(store: SchemaEntryStore, clock: Clock) -> SchemaEntryManager:
    return SchemaEntryManager(store=store, validator=default_schema_entry_validator(), clock=clock, journal=[])


def classify_schema_entry(score: float) -> str:
    """Names the band a schema entry score falls in."""
    if score < 36.6:
        return "critical"
    if score < 75.9:
        return "elevated"
    return "high"


def schema_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_schema_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_schema_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
