"""Schedule records: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduleRecordStatus(StrEnum):
    """Where a schedule record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduleRecord:
    """One schedule record, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    margin: float
    feature_name: str
    expires_at: int
    notes: str
    source: str
    name: str
    status: ScheduleRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduleRecordStatus) -> bool:
        match self.status:
            case ScheduleRecordStatus.PLANNED:
                return next_ == ScheduleRecordStatus.COMPLETED or next_ == ScheduleRecordStatus.CANCELLED
            case ScheduleRecordStatus.SCHEDULED:
                match next_:
                    case ScheduleRecordStatus.CANCELLED:
                        return True
                return False
            case ScheduleRecordStatus.IN_PROGRESS:
                match next_:
                    case ScheduleRecordStatus.COMPLETED | ScheduleRecordStatus.CANCELLED:
                        return True
                return False
            case ScheduleRecordStatus.COMPLETED:
                match next_:
                    case ScheduleRecordStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(self.margin - float(self.expires_at), 2)

    def copy(self) -> ScheduleRecord:
        return ScheduleRecord(
            code=self.code,
            title=self.title,
            label=self.label,
            margin=self.margin,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            notes=self.notes,
            source=self.source,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_schedule_record(code: str, title: str) -> ScheduleRecord:
    """Starts a schedule record in status planned."""
    return ScheduleRecord(
        code=code,
        title=title,
        label="",
        margin=0.0,
        feature_name="",
        expires_at=0,
        notes="",
        source="",
        name="",
        status=ScheduleRecordStatus.PLANNED,
    )


class ScheduleRecordRule(Protocol):
    """A rule a schedule record must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleRecord) -> list[str]: ...


@dataclass
class ScheduleRecordCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleRecordRequiredLabelRule:
    message: str

    def check(self, item: ScheduleRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleRecordAllowedSourceRule:
    allowed: list[str]

    def check(self, item: ScheduleRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is unknown"]
        return []


@dataclass
class ScheduleRecordRequiredCodeRule:
    message: str

    def check(self, item: ScheduleRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleRecordTitleLengthRule:
    max_length: int

    def check(self, item: ScheduleRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleRecordValidator:
    """Runs every rule of a schedule record."""

    rules: list[ScheduleRecordRule]

    def validate(self, item: ScheduleRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_record_validator() -> ScheduleRecordValidator:
    return ScheduleRecordValidator(
        rules=[ScheduleRecordCodeLengthRule(max_length=80), ScheduleRecordRequiredLabelRule(message="schedule record needs this field"), ScheduleRecordAllowedSourceRule(allowed=["strict", "lenient"]), ScheduleRecordRequiredCodeRule(message="schedule record needs an entry"), ScheduleRecordTitleLengthRule(max_length=16)],
    )


class ScheduleRecordStore(Protocol):
    """Keeps schedule records by code."""

    def find(self, code: str) -> ScheduleRecord | None: ...

    def save(self, item: ScheduleRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleRecord]: ...


@dataclass
class MemoryScheduleRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleRecord]
    order: list[str]

    def find(self, code: str) -> ScheduleRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleRecord) -> None:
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

    def list(self) -> list[ScheduleRecord]:
        out: list[ScheduleRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_record_store() -> ScheduleRecordStore:
    return MemoryScheduleRecordStore(items={}, order=[])


@dataclass
class CachedScheduleRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleRecordStore
    entries: dict[str, ScheduleRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleRecord]:
        return self.inner.list()


def new_cached_schedule_record_store(
    inner: MemoryScheduleRecordStore,
    ttl: int,
    clock: Clock,
) -> ScheduleRecordStore:
    return CachedScheduleRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleRecordQuery:
    """Selects schedule records. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleRecord) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleRecord]) -> list[ScheduleRecord]:
        matched: list[ScheduleRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_records(store: ScheduleRecordStore, query: ScheduleRecordQuery) -> list[ScheduleRecord]:
    return query.apply(store.list())


@dataclass
class ScheduleRecordDesk:
    """Moves schedule records through their life cycle and keeps a journal of what it did."""

    store: ScheduleRecordStore
    validator: ScheduleRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_schedule_record_desk(store: ScheduleRecordStore, clock: Clock) -> ScheduleRecordDesk:
    return ScheduleRecordDesk(store=store, validator=default_schedule_record_validator(), clock=clock, journal=[])


def normalize_schedule_record_code(code: str) -> str:
    """Puts a schedule record code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def schedule_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
