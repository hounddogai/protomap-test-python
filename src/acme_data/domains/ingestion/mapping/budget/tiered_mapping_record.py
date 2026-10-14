"""Tiered mapping records: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class TieredMappingRecordStatus(StrEnum):
    """Where a tiered mapping record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredMappingRecord:
    """The record of a tiered mapping record and its current status."""

    code: str
    label: str
    batch_size: int
    bytes_scanned: int
    ends_at: int
    region: str
    amount: float
    starts_at: int
    checksum: str
    notes: str
    status: TieredMappingRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMappingRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredMappingRecordStatus) -> bool:
        match self.status:
            case TieredMappingRecordStatus.PLANNED:
                return next_ == TieredMappingRecordStatus.COMPLETED or next_ == TieredMappingRecordStatus.CANCELLED
            case TieredMappingRecordStatus.SCHEDULED:
                match next_:
                    case TieredMappingRecordStatus.IN_PROGRESS | TieredMappingRecordStatus.COMPLETED:
                        return True
                return False
            case TieredMappingRecordStatus.IN_PROGRESS:
                return next_ == TieredMappingRecordStatus.COMPLETED or next_ == TieredMappingRecordStatus.CANCELLED
            case TieredMappingRecordStatus.COMPLETED:
                return next_ == TieredMappingRecordStatus.CANCELLED
        return False

    def move_to(self, next_: TieredMappingRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered mapping record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(float(self.batch_size) + float(self.bytes_scanned), 2)

    def copy(self) -> TieredMappingRecord:
        return TieredMappingRecord(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            bytes_scanned=self.bytes_scanned,
            ends_at=self.ends_at,
            region=self.region,
            amount=self.amount,
            starts_at=self.starts_at,
            checksum=self.checksum,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_mapping_record(code: str, label: str) -> TieredMappingRecord:
    """Starts a tiered mapping record in status planned."""
    return TieredMappingRecord(
        code=code,
        label=label,
        batch_size=0,
        bytes_scanned=0,
        ends_at=0,
        region="",
        amount=0.0,
        starts_at=0,
        checksum="",
        notes="",
        status=TieredMappingRecordStatus.PLANNED,
    )


class TieredMappingRecordRule(Protocol):
    """A rule a tiered mapping record must pass. Check returns its problems, or none."""

    def check(self, item: TieredMappingRecord) -> list[str]: ...


@dataclass
class TieredMappingRecordLabelLengthRule:
    max_length: int

    def check(self, item: TieredMappingRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMappingRecordBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: TieredMappingRecord) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class TieredMappingRecordRequiredChecksumRule:
    message: str

    def check(self, item: TieredMappingRecord) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMappingRecordRequiredCodeRule:
    message: str

    def check(self, item: TieredMappingRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredMappingRecordWindowRule:
    max_span: int

    def check(self, item: TieredMappingRecord) -> list[str]:
        if item.starts_at > item.ends_at:
            return ["starts at is after ends at"]
        if self.max_span > 0 and item.ends_at - item.starts_at > self.max_span:
            return [f"spans more than {self.max_span} seconds"]
        return []


@dataclass
class TieredMappingRecordAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredMappingRecord) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredMappingRecordValidator:
    """Runs every rule of a tiered mapping record."""

    rules: list[TieredMappingRecordRule]

    def validate(self, item: TieredMappingRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredMappingRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMappingRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_mapping_record_validator() -> TieredMappingRecordValidator:
    return TieredMappingRecordValidator(
        rules=[TieredMappingRecordLabelLengthRule(max_length=3600), TieredMappingRecordBatchSizeRangeRule(min=120, max=255), TieredMappingRecordRequiredChecksumRule(message="tiered mapping record needs a value"), TieredMappingRecordRequiredCodeRule(message="tiered mapping record needs a value"), TieredMappingRecordWindowRule(max_span=16), TieredMappingRecordAmountRangeRule(min=8.5, max=4724.4)],
    )


class TieredMappingRecordStore(Protocol):
    """Keeps tiered mapping records by code."""

    def find(self, code: str) -> TieredMappingRecord | None: ...

    def save(self, item: TieredMappingRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMappingRecord]: ...


@dataclass
class MemoryTieredMappingRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMappingRecord]
    order: list[str]

    def find(self, code: str) -> TieredMappingRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMappingRecord) -> None:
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

    def list(self) -> list[TieredMappingRecord]:
        out: list[TieredMappingRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_mapping_record_store() -> TieredMappingRecordStore:
    return MemoryTieredMappingRecordStore(items={}, order=[])


@dataclass
class CachedTieredMappingRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMappingRecordStore
    entries: dict[str, TieredMappingRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMappingRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMappingRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMappingRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMappingRecord]:
        return self.inner.list()


def new_cached_tiered_mapping_record_store(
    inner: MemoryTieredMappingRecordStore,
    ttl: int,
    clock: Clock,
) -> TieredMappingRecordStore:
    return CachedTieredMappingRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMappingRecordQuery:
    """Selects tiered mapping records. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMappingRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMappingRecord]) -> list[TieredMappingRecord]:
        matched: list[TieredMappingRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_mapping_records(
    store: TieredMappingRecordStore,
    query: TieredMappingRecordQuery,
) -> list[TieredMappingRecord]:
    return query.apply(store.list())


@dataclass
class TieredMappingRecordView:
    """How screens and exports show a tiered mapping record."""

    code_text: str
    label_text: str
    batch_size: str
    bytes_scanned: str
    ends_at: str
    region: str
    amount: str
    starts_at: str
    checksum: str
    notes_text: str
    status_label: str


def to_tiered_mapping_record_view(item: TieredMappingRecord) -> TieredMappingRecordView:
    return TieredMappingRecordView(
        code_text=item.code,
        label_text=item.label,
        batch_size=str(item.batch_size),
        bytes_scanned=str(item.bytes_scanned),
        ends_at=str(item.ends_at),
        region=item.region,
        amount=format(item.amount, ".2f"),
        starts_at=str(item.starts_at),
        checksum=truncate(item.checksum, 120),
        notes_text=truncate(item.notes, 40),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_mapping_record_views(items: list[TieredMappingRecord]) -> list[TieredMappingRecordView]:
    views: list[TieredMappingRecordView] = []
    for item in items:
        views.append(to_tiered_mapping_record_view(item))
    return views


def sum_tiered_mapping_record_view(view: TieredMappingRecordView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_batch_size) + float(parsed_bytes_scanned) + float(parsed_ends_at)


@dataclass
class TieredMappingRecordWorkflow:
    """Moves tiered mapping records through their life cycle and keeps a journal of what it did."""

    store: TieredMappingRecordStore
    validator: TieredMappingRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered mapping record {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredMappingRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered mapping record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredMappingRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_tiered_mapping_record_workflow(
    store: TieredMappingRecordStore,
    clock: Clock,
) -> TieredMappingRecordWorkflow:
    return TieredMappingRecordWorkflow(
        store=store,
        validator=default_tiered_mapping_record_validator(),
        clock=clock,
        journal=[],
    )


def normalize_tiered_mapping_record_code(code: str) -> str:
    """Puts a tiered mapping record code in its canonical TMR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TMR-"):
        return clean
    return f"TMR-{clean.replace(' ', '-')}"


def merge_tiered_mapping_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
