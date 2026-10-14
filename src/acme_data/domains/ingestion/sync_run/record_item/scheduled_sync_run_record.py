"""Scheduled sync run records: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.run_cycle.global_sync_run_cycle import global_sync_run_cycle_bucket
from acme_data.domains.ingestion.sync_run.run_cycle.regional_sync_run_entry import RegionalSyncRunEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledSyncRunRecordStatus(StrEnum):
    """Where a scheduled sync run record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledSyncRunRecord:
    """A scheduled sync run record as the sync run team keeps it."""

    code: str
    name: str
    active: bool
    version: int
    maximum: float
    feature_name: str
    cost: float
    minimum: float
    capacity: int
    duration_minutes: int
    title: str
    status: ScheduledSyncRunRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSyncRunRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSyncRunRecordStatus) -> bool:
        match self.status:
            case ScheduledSyncRunRecordStatus.DRAFT:
                return next_ == ScheduledSyncRunRecordStatus.PENDING
            case ScheduledSyncRunRecordStatus.PENDING:
                return next_ == ScheduledSyncRunRecordStatus.ACTIVE or next_ == ScheduledSyncRunRecordStatus.CLOSED
            case ScheduledSyncRunRecordStatus.ACTIVE:
                return next_ == ScheduledSyncRunRecordStatus.SUSPENDED or next_ == ScheduledSyncRunRecordStatus.CLOSED
            case ScheduledSyncRunRecordStatus.SUSPENDED:
                match next_:
                    case ScheduledSyncRunRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledSyncRunRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled sync run record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_value(self) -> float:
        return round(self.maximum + float(self.duration_minutes), 2)

    def copy(self) -> ScheduledSyncRunRecord:
        return ScheduledSyncRunRecord(
            code=self.code,
            name=self.name,
            active=self.active,
            version=self.version,
            maximum=self.maximum,
            feature_name=self.feature_name,
            cost=self.cost,
            minimum=self.minimum,
            capacity=self.capacity,
            duration_minutes=self.duration_minutes,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_sync_run_record(code: str, name: str) -> ScheduledSyncRunRecord:
    """Starts a scheduled sync run record in status draft."""
    return ScheduledSyncRunRecord(
        code=code,
        name=name,
        active=False,
        version=0,
        maximum=0.0,
        feature_name="",
        cost=0.0,
        minimum=0.0,
        capacity=0,
        duration_minutes=0,
        title="",
        status=ScheduledSyncRunRecordStatus.DRAFT,
    )


class ScheduledSyncRunRecordRule(Protocol):
    """A rule a scheduled sync run record must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSyncRunRecord) -> list[str]: ...


@dataclass
class ScheduledSyncRunRecordCostRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledSyncRunRecord) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSyncRunRecordRequiredFeatureNameRule:
    message: str

    def check(self, item: ScheduledSyncRunRecord) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSyncRunRecordCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledSyncRunRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSyncRunRecordValidator:
    """Runs every rule of a scheduled sync run record."""

    rules: list[ScheduledSyncRunRecordRule]

    def validate(self, item: ScheduledSyncRunRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledSyncRunRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSyncRunRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_sync_run_record_validator() -> ScheduledSyncRunRecordValidator:
    return ScheduledSyncRunRecordValidator(
        rules=[ScheduledSyncRunRecordCostRangeRule(min=5.4, max=1774.2), ScheduledSyncRunRecordRequiredFeatureNameRule(message="scheduled sync run record needs this field"), ScheduledSyncRunRecordCodeLengthRule(max_length=16)],
    )


class ScheduledSyncRunRecordStore(Protocol):
    """Keeps scheduled sync run records by code."""

    def find(self, code: str) -> ScheduledSyncRunRecord | None: ...

    def save(self, item: ScheduledSyncRunRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSyncRunRecord]: ...


@dataclass
class MemoryScheduledSyncRunRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSyncRunRecord]
    order: list[str]

    def find(self, code: str) -> ScheduledSyncRunRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSyncRunRecord) -> None:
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

    def list(self) -> list[ScheduledSyncRunRecord]:
        out: list[ScheduledSyncRunRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_sync_run_record_store() -> ScheduledSyncRunRecordStore:
    return MemoryScheduledSyncRunRecordStore(items={}, order=[])


@dataclass
class CachedScheduledSyncRunRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSyncRunRecordStore
    entries: dict[str, ScheduledSyncRunRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSyncRunRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSyncRunRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSyncRunRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSyncRunRecord]:
        return self.inner.list()


def new_cached_scheduled_sync_run_record_store(
    inner: MemoryScheduledSyncRunRecordStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSyncRunRecordStore:
    return CachedScheduledSyncRunRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSyncRunRecordQuery:
    """Selects scheduled sync run records. Empty fields match all."""

    name: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSyncRunRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSyncRunRecord]) -> list[ScheduledSyncRunRecord]:
        matched: list[ScheduledSyncRunRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_sync_run_records(
    store: ScheduledSyncRunRecordStore,
    query: ScheduledSyncRunRecordQuery,
) -> list[ScheduledSyncRunRecord]:
    return query.apply(store.list())


class ScheduledSyncRunRecordFactor(Protocol):
    """One step of the scheduled sync run record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSyncRunRecord, value: float) -> float: ...


@dataclass
class RoundingScheduledSyncRunRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSyncRunRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledSyncRunRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSyncRunRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledSyncRunRecordVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ScheduledSyncRunRecord, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class ScheduledSyncRunRecordEngine:
    """Runs the scheduled sync run record steps in order and keeps a trace of each."""

    steps: list[ScheduledSyncRunRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledSyncRunRecord) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ScheduledSyncRunRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_sync_run_record_engine() -> ScheduledSyncRunRecordEngine:
    return ScheduledSyncRunRecordEngine(
        steps=[RoundingScheduledSyncRunRecordAdjuster(step=1.0), TieredScheduledSyncRunRecordAdjuster(bounds=[1876.0, 8555.0, 8828.0], rates=[0.93, 1.07, 1.13]), ScheduledSyncRunRecordVersionOffsetAdjuster(weight=1.89)],
        trace=[],
        floor=1.2,
        ceiling=76341.6,
    )


def merge_scheduled_sync_run_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_sync_run_record_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_regional_sync_run_entries_for_record(items: list[RegionalSyncRunEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_scheduled_sync_run_records_from_entry(items: list[RegionalSyncRunEntry]) -> list[ScheduledSyncRunRecord]:
    out: list[ScheduledSyncRunRecord] = []
    for item in items:
        derived = new_scheduled_sync_run_record(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_scheduled_sync_run_record(item: ScheduledSyncRunRecord) -> str:
    return global_sync_run_cycle_bucket(item.net_value())
