"""Mapping records: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.rule.backfill_notice import normalize_backfill_notice_code
from acme_data.domains.ingestion.backfill.rule.backfill_rule import BackfillRule
from acme_data.domains.ingestion.throttle.quota.throttle_allocation import (
    ThrottleAllocation,
    throttle_allocation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class MappingRecordStatus(StrEnum):
    """Where a mapping record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MappingRecord:
    """The record of a mapping record and its current status."""

    code: str
    name: str
    active: bool
    created_at: int
    column: str
    schema_version: int
    timezone: str
    description: str
    status: MappingRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MappingRecordStatus) -> bool:
        match self.status:
            case MappingRecordStatus.PLANNED:
                return next_ == MappingRecordStatus.IN_PROGRESS
            case MappingRecordStatus.SCHEDULED:
                match next_:
                    case MappingRecordStatus.COMPLETED:
                        return True
                return False
            case MappingRecordStatus.IN_PROGRESS:
                return next_ == MappingRecordStatus.COMPLETED
            case MappingRecordStatus.COMPLETED:
                match next_:
                    case MappingRecordStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.created_at) + float(self.schema_version), 2)

    def copy(self) -> MappingRecord:
        return MappingRecord(
            code=self.code,
            name=self.name,
            active=self.active,
            created_at=self.created_at,
            column=self.column,
            schema_version=self.schema_version,
            timezone=self.timezone,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_mapping_record(code: str, name: str) -> MappingRecord:
    """Starts a mapping record in status planned."""
    return MappingRecord(
        code=code,
        name=name,
        active=False,
        created_at=0,
        column="",
        schema_version=0,
        timezone="",
        description="",
        status=MappingRecordStatus.PLANNED,
    )


class MappingRecordRule(Protocol):
    """A rule a mapping record must pass. Check returns its problems, or none."""

    def check(self, item: MappingRecord) -> list[str]: ...


@dataclass
class MappingRecordRequiredColumnRule:
    message: str

    def check(self, item: MappingRecord) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingRecordSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: MappingRecord) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingRecordCodePrefixRule:
    prefix: str

    def check(self, item: MappingRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingRecordCodeLengthRule:
    max_length: int

    def check(self, item: MappingRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingRecordValidator:
    """Runs every rule of a mapping record."""

    rules: list[MappingRecordRule]

    def validate(self, item: MappingRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_record_validator() -> MappingRecordValidator:
    return MappingRecordValidator(
        rules=[MappingRecordRequiredColumnRule(message="mapping record needs this field"), MappingRecordSchemaVersionRangeRule(min=1000, max=86400), MappingRecordCodePrefixRule(prefix="REF"), MappingRecordCodeLengthRule(max_length=255)],
    )


class MappingRecordStore(Protocol):
    """Keeps mapping records by code."""

    def find(self, code: str) -> MappingRecord | None: ...

    def save(self, item: MappingRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingRecord]: ...


@dataclass
class MemoryMappingRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingRecord]
    order: list[str]

    def find(self, code: str) -> MappingRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingRecord) -> None:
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

    def list(self) -> list[MappingRecord]:
        out: list[MappingRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_record_store() -> MappingRecordStore:
    return MemoryMappingRecordStore(items={}, order=[])


@dataclass
class CachedMappingRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingRecordStore
    entries: dict[str, MappingRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingRecord]:
        return self.inner.list()


def new_cached_mapping_record_store(inner: MemoryMappingRecordStore, ttl: int, clock: Clock) -> MappingRecordStore:
    return CachedMappingRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingRecordQuery:
    """Selects mapping records. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingRecord]) -> list[MappingRecord]:
        matched: list[MappingRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_records(store: MappingRecordStore, query: MappingRecordQuery) -> list[MappingRecord]:
    return query.apply(store.list())


class MappingRecordModifier(Protocol):
    """One step of the mapping record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingRecord, value: float) -> float: ...


@dataclass
class RoundingMappingRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MappingRecordSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: MappingRecord, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class TieredMappingRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedMappingRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMappingRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MappingRecordEngine:
    """Runs the mapping record steps in order and keeps a trace of each."""

    steps: list[MappingRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingRecord) -> float:
        current = item.effective_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_record_engine(flags: Registry) -> MappingRecordEngine:
    return MappingRecordEngine(
        steps=[RoundingMappingRecordAdjuster(step=0.05), MappingRecordSchemaVersionOffsetAdjuster(weight=0.6), TieredMappingRecordAdjuster(bounds=[2555.0, 3678.0, 4772.0], rates=[0.98, 1.08, 1.07]), FlaggedMappingRecordAdjuster(flags=flags, flag="mapping-record-pending", percent=-0.3), CapMappingRecordAdjuster(cap=27530.0)],
        trace=[],
        floor=2.7,
        ceiling=68284.9,
    )


@dataclass
class MappingRecordView:
    """How screens and exports show a mapping record."""

    code: str
    name_text: str
    active: str
    created_at_text: str
    column: str
    schema_version: str
    timezone: str
    description_text: str
    status_label: str


def to_mapping_record_view(item: MappingRecord) -> MappingRecordView:
    return MappingRecordView(
        code=item.code,
        name_text=item.name,
        active=f"{item.active}",
        created_at_text=str(item.created_at),
        column=truncate(item.column, 64),
        schema_version=str(item.schema_version),
        timezone=item.timezone,
        description_text=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_record_views(items: list[MappingRecord]) -> list[MappingRecordView]:
    views: list[MappingRecordView] = []
    for item in items:
        views.append(to_mapping_record_view(item))
    return views


def sum_mapping_record_view(view: MappingRecordView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_created_at) + float(parsed_schema_version)


@dataclass
class MappingRecordWorkflow:
    """Moves mapping records through their life cycle and keeps a journal of what it did."""

    store: MappingRecordStore
    validator: MappingRecordValidator
    clock: Clock
    journal: list[str]
    engine: MappingRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping record {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingRecordStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingRecordStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping record {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_mapping_record_workflow(store: MappingRecordStore, clock: Clock, flags: Registry) -> MappingRecordWorkflow:
    return MappingRecordWorkflow(
        store=store,
        validator=default_mapping_record_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_record_engine(flags),
    )


def mapping_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_mapping_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_throttle_allocations_for_record(items: list[ThrottleAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_mapping_records_from_allocation(items: list[ThrottleAllocation]) -> list[MappingRecord]:
    out: list[MappingRecord] = []
    for item in items:
        derived = new_mapping_record(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_mapping_record(item: MappingRecord) -> float:
    return throttle_allocation_weight(6, True)


def summarize_backfill_rules_for_record(items: list[BackfillRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_mapping_records_from_rule(items: list[BackfillRule]) -> list[MappingRecord]:
    out: list[MappingRecord] = []
    for item in items:
        derived = new_mapping_record(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_mapping_record(item: MappingRecord) -> str:
    return normalize_backfill_notice_code(item.code)
