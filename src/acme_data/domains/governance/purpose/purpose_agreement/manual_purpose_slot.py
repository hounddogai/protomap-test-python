"""Manual purpose slots: the record, its validation rules, stores, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_batch.batched_audit_batch import BatchedAuditBatch
from acme_data.domains.governance.audit.audit_batch.scheduled_audit_claim import scheduled_audit_claim_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ManualPurposeSlotStatus(StrEnum):
    """Where a manual purpose slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualPurposeSlot:
    """A manual purpose slot. Its code is unique within a tenant."""

    code: str
    title: str
    notes: str
    duration_minutes: int
    country: str
    schema_version: int
    null_ratio: float
    revision: int
    status: ManualPurposeSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPurposeSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualPurposeSlotStatus) -> bool:
        match self.status:
            case ManualPurposeSlotStatus.DRAFT:
                return next_ == ManualPurposeSlotStatus.PENDING or next_ == ManualPurposeSlotStatus.CLOSED
            case ManualPurposeSlotStatus.PENDING:
                return next_ == ManualPurposeSlotStatus.ACTIVE or next_ == ManualPurposeSlotStatus.SUSPENDED
            case ManualPurposeSlotStatus.ACTIVE:
                return next_ == ManualPurposeSlotStatus.SUSPENDED
            case ManualPurposeSlotStatus.SUSPENDED:
                return next_ == ManualPurposeSlotStatus.CLOSED
        return False

    def move_to(self, next_: ManualPurposeSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual purpose slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.revision) - float(self.schema_version), 2)

    def copy(self) -> ManualPurposeSlot:
        return ManualPurposeSlot(
            code=self.code,
            title=self.title,
            notes=self.notes,
            duration_minutes=self.duration_minutes,
            country=self.country,
            schema_version=self.schema_version,
            null_ratio=self.null_ratio,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_purpose_slot(code: str, title: str) -> ManualPurposeSlot:
    """Starts a manual purpose slot in status draft."""
    return ManualPurposeSlot(
        code=code,
        title=title,
        notes="",
        duration_minutes=0,
        country="",
        schema_version=0,
        null_ratio=0.0,
        revision=0,
        status=ManualPurposeSlotStatus.DRAFT,
    )


class ManualPurposeSlotRule(Protocol):
    """A rule a manual purpose slot must pass. Check returns its problems, or none."""

    def check(self, item: ManualPurposeSlot) -> list[str]: ...


@dataclass
class ManualPurposeSlotSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualPurposeSlot) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ManualPurposeSlotRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualPurposeSlot) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualPurposeSlotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ManualPurposeSlot) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualPurposeSlotRequiredCountryRule:
    message: str

    def check(self, item: ManualPurposeSlot) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualPurposeSlotCountryLengthRule:
    max_length: int

    def check(self, item: ManualPurposeSlot) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualPurposeSlotValidator:
    """Runs every rule of a manual purpose slot."""

    rules: list[ManualPurposeSlotRule]

    def validate(self, item: ManualPurposeSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualPurposeSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualPurposeSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_purpose_slot_validator() -> ManualPurposeSlotValidator:
    return ManualPurposeSlotValidator(
        rules=[ManualPurposeSlotSchemaVersionRangeRule(min=64, max=1000), ManualPurposeSlotRevisionRangeRule(min=80, max=1000), ManualPurposeSlotDurationMinutesRangeRule(min=64, max=3600), ManualPurposeSlotRequiredCountryRule(message="manual purpose slot needs an entry"), ManualPurposeSlotCountryLengthRule(max_length=16)],
    )


class ManualPurposeSlotStore(Protocol):
    """Keeps manual purpose slots by code."""

    def find(self, code: str) -> ManualPurposeSlot | None: ...

    def save(self, item: ManualPurposeSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPurposeSlot]: ...


@dataclass
class MemoryManualPurposeSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPurposeSlot]
    order: list[str]

    def find(self, code: str) -> ManualPurposeSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPurposeSlot) -> None:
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

    def list(self) -> list[ManualPurposeSlot]:
        out: list[ManualPurposeSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_purpose_slot_store() -> ManualPurposeSlotStore:
    return MemoryManualPurposeSlotStore(items={}, order=[])


@dataclass
class CachedManualPurposeSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPurposeSlotStore
    entries: dict[str, ManualPurposeSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPurposeSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPurposeSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPurposeSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPurposeSlot]:
        return self.inner.list()


def new_cached_manual_purpose_slot_store(
    inner: MemoryManualPurposeSlotStore,
    ttl: int,
    clock: Clock,
) -> ManualPurposeSlotStore:
    return CachedManualPurposeSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualPurposeSlotQuery:
    """Selects manual purpose slots. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPurposeSlot) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPurposeSlot]) -> list[ManualPurposeSlot]:
        matched: list[ManualPurposeSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_purpose_slots(
    store: ManualPurposeSlotStore,
    query: ManualPurposeSlotQuery,
) -> list[ManualPurposeSlot]:
    return query.apply(store.list())


def manual_purpose_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97929.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97929.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_purpose_slot_code(code: str) -> str:
    """Puts a manual purpose slot code in its canonical MPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MPS-"):
        return clean
    return f"MPS-{clean.replace(' ', '-')}"


def summarize_batched_audit_batches_for_slot(items: list[BatchedAuditBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_manual_purpose_slots_from_batch(items: list[BatchedAuditBatch]) -> list[ManualPurposeSlot]:
    out: list[ManualPurposeSlot] = []
    for item in items:
        derived = new_manual_purpose_slot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_manual_purpose_slot(item: ManualPurposeSlot) -> str:
    return scheduled_audit_claim_bucket(item.projected_exposure())
