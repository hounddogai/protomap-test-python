"""Sync run records: the record, its validation rules, stores, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.snapshot.connector_snapshot import connector_snapshot_weight
from acme_data.domains.ingestion.connector.snapshot.connector_summary import ConnectorSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class SyncRunRecordStatus(StrEnum):
    """Where a sync run record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SyncRunRecord:
    """One sync run record, with what the planners need to act on it."""

    code: str
    title: str
    region: str
    label: str
    category: str
    ends_at: int
    priority: int
    model_id: str
    floor_value: float
    row_count: int
    status: SyncRunRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SyncRunRecordStatus) -> bool:
        match self.status:
            case SyncRunRecordStatus.PLANNED:
                return next_ == SyncRunRecordStatus.SCHEDULED or next_ == SyncRunRecordStatus.COMPLETED
            case SyncRunRecordStatus.SCHEDULED:
                match next_:
                    case SyncRunRecordStatus.IN_PROGRESS | SyncRunRecordStatus.CANCELLED:
                        return True
                return False
            case SyncRunRecordStatus.IN_PROGRESS:
                return next_ == SyncRunRecordStatus.COMPLETED or next_ == SyncRunRecordStatus.CANCELLED
            case SyncRunRecordStatus.COMPLETED:
                match next_:
                    case SyncRunRecordStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(float(self.priority) + float(self.row_count), 2)

    def copy(self) -> SyncRunRecord:
        return SyncRunRecord(
            code=self.code,
            title=self.title,
            region=self.region,
            label=self.label,
            category=self.category,
            ends_at=self.ends_at,
            priority=self.priority,
            model_id=self.model_id,
            floor_value=self.floor_value,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_sync_run_record(code: str, title: str) -> SyncRunRecord:
    """Starts a sync run record in status planned."""
    return SyncRunRecord(
        code=code,
        title=title,
        region="",
        label="",
        category="",
        ends_at=0,
        priority=0,
        model_id="",
        floor_value=0.0,
        row_count=0,
        status=SyncRunRecordStatus.PLANNED,
    )


class SyncRunRecordRule(Protocol):
    """A rule a sync run record must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunRecord) -> list[str]: ...


@dataclass
class SyncRunRecordEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunRecord) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunRecordPriorityRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunRecord) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class SyncRunRecordLabelLengthRule:
    max_length: int

    def check(self, item: SyncRunRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunRecordCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunRecordRequiredTitleRule:
    message: str

    def check(self, item: SyncRunRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunRecordValidator:
    """Runs every rule of a sync run record."""

    rules: list[SyncRunRecordRule]

    def validate(self, item: SyncRunRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SyncRunRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_record_validator() -> SyncRunRecordValidator:
    return SyncRunRecordValidator(
        rules=[SyncRunRecordEndsAtRangeRule(min=1000, max=3600), SyncRunRecordPriorityRangeRule(min=16, max=64), SyncRunRecordLabelLengthRule(max_length=255), SyncRunRecordCodeLengthRule(max_length=255), SyncRunRecordRequiredTitleRule(message="sync run record needs an entry")],
    )


class SyncRunRecordStore(Protocol):
    """Keeps sync run records by code."""

    def find(self, code: str) -> SyncRunRecord | None: ...

    def save(self, item: SyncRunRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunRecord]: ...


@dataclass
class MemorySyncRunRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunRecord]
    order: list[str]

    def find(self, code: str) -> SyncRunRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunRecord) -> None:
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

    def list(self) -> list[SyncRunRecord]:
        out: list[SyncRunRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_record_store() -> SyncRunRecordStore:
    return MemorySyncRunRecordStore(items={}, order=[])


@dataclass
class CachedSyncRunRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunRecordStore
    entries: dict[str, SyncRunRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunRecord]:
        return self.inner.list()


def new_cached_sync_run_record_store(inner: MemorySyncRunRecordStore, ttl: int, clock: Clock) -> SyncRunRecordStore:
    return CachedSyncRunRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunRecordQuery:
    """Selects sync run records. Empty fields match all."""

    region: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunRecord]) -> list[SyncRunRecord]:
        matched: list[SyncRunRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_records(store: SyncRunRecordStore, query: SyncRunRecordQuery) -> list[SyncRunRecord]:
    return query.apply(store.list())


class SyncRunRecordAdjuster(Protocol):
    """One step of the sync run record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunRecord, value: float) -> float: ...


@dataclass
class TieredSyncRunRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSyncRunRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SyncRunRecordPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: SyncRunRecord, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class SyncRunRecordEngine:
    """Runs the sync run record steps in order and keeps a trace of each."""

    steps: list[SyncRunRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunRecord) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[SyncRunRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_record_engine() -> SyncRunRecordEngine:
    return SyncRunRecordEngine(
        steps=[TieredSyncRunRecordAdjuster(bounds=[1517.0, 2924.0, 5308.0], rates=[1.07, 0.83, 0.99]), RoundingSyncRunRecordAdjuster(step=0.1), SyncRunRecordPriorityOffsetAdjuster(weight=1.96)],
        trace=[],
        floor=3.6,
        ceiling=6185.5,
    )


def sync_run_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83737.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83737.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_sync_run_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def sync_run_record_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_connector_summaries_for_record(items: list[ConnectorSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_sync_run_records_from_summary(items: list[ConnectorSummary]) -> list[SyncRunRecord]:
    out: list[SyncRunRecord] = []
    for item in items:
        derived = new_sync_run_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_sync_run_record(item: SyncRunRecord) -> float:
    return connector_snapshot_weight(7, True)
