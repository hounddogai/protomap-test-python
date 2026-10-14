"""Batched exposure records: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.group.manual_variant_group import normalize_manual_variant_group_code
from acme_data.domains.experimentation.variant.group.rolling_variant_draft import RollingVariantDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class BatchedExposureRecordStatus(StrEnum):
    """Where a batched exposure record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedExposureRecord:
    """A batched exposure record. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    schema_version: int
    pinned: bool
    summary: str
    batch_size: int
    partition: str
    status: BatchedExposureRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExposureRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedExposureRecordStatus) -> bool:
        match self.status:
            case BatchedExposureRecordStatus.PLANNED:
                match next_:
                    case BatchedExposureRecordStatus.COMPLETED:
                        return True
                return False
            case BatchedExposureRecordStatus.SCHEDULED:
                return next_ == BatchedExposureRecordStatus.COMPLETED
            case BatchedExposureRecordStatus.IN_PROGRESS:
                match next_:
                    case BatchedExposureRecordStatus.COMPLETED | BatchedExposureRecordStatus.CANCELLED:
                        return True
                return False
            case BatchedExposureRecordStatus.COMPLETED:
                return next_ == BatchedExposureRecordStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedExposureRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched exposure record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.batch_size) * float(self.schema_version), 2)

    def copy(self) -> BatchedExposureRecord:
        return BatchedExposureRecord(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            pinned=self.pinned,
            summary=self.summary,
            batch_size=self.batch_size,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_exposure_record(code: str, label: str) -> BatchedExposureRecord:
    """Starts a batched exposure record in status planned."""
    return BatchedExposureRecord(
        code=code,
        label=label,
        starts_at=0,
        schema_version=0,
        pinned=False,
        summary="",
        batch_size=0,
        partition="",
        status=BatchedExposureRecordStatus.PLANNED,
    )


class BatchedExposureRecordRule(Protocol):
    """A rule a batched exposure record must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExposureRecord) -> list[str]: ...


@dataclass
class BatchedExposureRecordRequiredSummaryRule:
    message: str

    def check(self, item: BatchedExposureRecord) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposureRecordPinnedGuardRule:
    limit: int

    def check(self, item: BatchedExposureRecord) -> list[str]:
        if item.pinned and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class BatchedExposureRecordAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: BatchedExposureRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is out of range"]
        return []


@dataclass
class BatchedExposureRecordRequiredLabelRule:
    message: str

    def check(self, item: BatchedExposureRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExposureRecordPartitionLengthRule:
    max_length: int

    def check(self, item: BatchedExposureRecord) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExposureRecordValidator:
    """Runs every rule of a batched exposure record."""

    rules: list[BatchedExposureRecordRule]

    def validate(self, item: BatchedExposureRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedExposureRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExposureRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_exposure_record_validator() -> BatchedExposureRecordValidator:
    return BatchedExposureRecordValidator(
        rules=[BatchedExposureRecordRequiredSummaryRule(message="batched exposure record needs an entry"), BatchedExposureRecordPinnedGuardRule(limit=32), BatchedExposureRecordAllowedPartitionRule(allowed=["seasonal", "batched"]), BatchedExposureRecordRequiredLabelRule(message="batched exposure record needs this field"), BatchedExposureRecordPartitionLengthRule(max_length=120)],
    )


class BatchedExposureRecordStore(Protocol):
    """Keeps batched exposure records by code."""

    def find(self, code: str) -> BatchedExposureRecord | None: ...

    def save(self, item: BatchedExposureRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExposureRecord]: ...


@dataclass
class MemoryBatchedExposureRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExposureRecord]
    order: list[str]

    def find(self, code: str) -> BatchedExposureRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExposureRecord) -> None:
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

    def list(self) -> list[BatchedExposureRecord]:
        out: list[BatchedExposureRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_exposure_record_store() -> BatchedExposureRecordStore:
    return MemoryBatchedExposureRecordStore(items={}, order=[])


@dataclass
class CachedBatchedExposureRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExposureRecordStore
    entries: dict[str, BatchedExposureRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExposureRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExposureRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExposureRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExposureRecord]:
        return self.inner.list()


def new_cached_batched_exposure_record_store(
    inner: MemoryBatchedExposureRecordStore,
    ttl: int,
    clock: Clock,
) -> BatchedExposureRecordStore:
    return CachedBatchedExposureRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExposureRecordQuery:
    """Selects batched exposure records. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExposureRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExposureRecord]) -> list[BatchedExposureRecord]:
        matched: list[BatchedExposureRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_exposure_records(
    store: BatchedExposureRecordStore,
    query: BatchedExposureRecordQuery,
) -> list[BatchedExposureRecord]:
    return query.apply(store.list())


@dataclass
class BatchedExposureRecordService:
    """Moves batched exposure records through their life cycle and keeps a journal of what it did."""

    store: BatchedExposureRecordStore
    validator: BatchedExposureRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure record {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedExposureRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched exposure record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedExposureRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_batched_exposure_record_service(
    store: BatchedExposureRecordStore,
    clock: Clock,
) -> BatchedExposureRecordService:
    return BatchedExposureRecordService(
        store=store,
        validator=default_batched_exposure_record_validator(),
        clock=clock,
        journal=[],
    )


def merge_batched_exposure_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_exposure_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_exposure_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_rolling_variant_drafts_for_record(items: list[RollingVariantDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_batched_exposure_records_from_draft(items: list[RollingVariantDraft]) -> list[BatchedExposureRecord]:
    out: list[BatchedExposureRecord] = []
    for item in items:
        derived = new_batched_exposure_record(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_batched_exposure_record(item: BatchedExposureRecord) -> str:
    return normalize_manual_variant_group_code(item.code)
