"""Retention records: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RetentionRecordStatus(StrEnum):
    """Where a retention record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RetentionRecord:
    """The record of a retention record and its current status."""

    code: str
    name: str
    freshness_hours: int
    rate: float
    checksum: str
    created_at: int
    attempts: int
    currency: str
    status: RetentionRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RetentionRecordStatus) -> bool:
        match self.status:
            case RetentionRecordStatus.OPEN:
                return next_ == RetentionRecordStatus.IN_REVIEW
            case RetentionRecordStatus.IN_REVIEW:
                return next_ == RetentionRecordStatus.RESOLVED or next_ == RetentionRecordStatus.REOPENED
            case RetentionRecordStatus.RESOLVED:
                match next_:
                    case RetentionRecordStatus.REOPENED | RetentionRecordStatus.ARCHIVED:
                        return True
                return False
            case RetentionRecordStatus.REOPENED:
                return next_ == RetentionRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: RetentionRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.created_at) * float(self.attempts), 2)

    def copy(self) -> RetentionRecord:
        return RetentionRecord(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            rate=self.rate,
            checksum=self.checksum,
            created_at=self.created_at,
            attempts=self.attempts,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_record(code: str, name: str) -> RetentionRecord:
    """Starts a retention record in status open."""
    return RetentionRecord(
        code=code,
        name=name,
        freshness_hours=0,
        rate=0.0,
        checksum="",
        created_at=0,
        attempts=0,
        currency="",
        status=RetentionRecordStatus.OPEN,
    )


class RetentionRecordRule(Protocol):
    """A rule a retention record must pass. Check returns its problems, or none."""

    def check(self, item: RetentionRecord) -> list[str]: ...


@dataclass
class RetentionRecordAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RetentionRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class RetentionRecordAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RetentionRecord) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionRecordNameLengthRule:
    max_length: int

    def check(self, item: RetentionRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionRecordValidator:
    """Runs every rule of a retention record."""

    rules: list[RetentionRecordRule]

    def validate(self, item: RetentionRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_record_validator() -> RetentionRecordValidator:
    return RetentionRecordValidator(
        rules=[RetentionRecordAllowedCodeRule(allowed=["tiered", "default", "lenient"]), RetentionRecordAttemptsRangeRule(min=80, max=255), RetentionRecordNameLengthRule(max_length=120)],
    )


class RetentionRecordStore(Protocol):
    """Keeps retention records by code."""

    def find(self, code: str) -> RetentionRecord | None: ...

    def save(self, item: RetentionRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionRecord]: ...


@dataclass
class MemoryRetentionRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionRecord]
    order: list[str]

    def find(self, code: str) -> RetentionRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionRecord) -> None:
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

    def list(self) -> list[RetentionRecord]:
        out: list[RetentionRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_record_store() -> RetentionRecordStore:
    return MemoryRetentionRecordStore(items={}, order=[])


@dataclass
class CachedRetentionRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionRecordStore
    entries: dict[str, RetentionRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionRecord]:
        return self.inner.list()


def new_cached_retention_record_store(
    inner: MemoryRetentionRecordStore,
    ttl: int,
    clock: Clock,
) -> RetentionRecordStore:
    return CachedRetentionRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionRecordQuery:
    """Selects retention records. Empty fields match all."""

    name: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionRecord]) -> list[RetentionRecord]:
        matched: list[RetentionRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_records(store: RetentionRecordStore, query: RetentionRecordQuery) -> list[RetentionRecord]:
    return query.apply(store.list())


class RetentionRecordFactor(Protocol):
    """One step of the retention record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionRecord, value: float) -> float: ...


@dataclass
class PercentRetentionRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRetentionRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RetentionRecordCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: RetentionRecord, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class RetentionRecordEngine:
    """Runs the retention record steps in order and keeps a trace of each."""

    steps: list[RetentionRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RetentionRecord) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_retention_record_engine() -> RetentionRecordEngine:
    return RetentionRecordEngine(
        steps=[PercentRetentionRecordAdjuster(percent=24.1), RoundingRetentionRecordAdjuster(step=0.1), RetentionRecordCreatedAtOffsetAdjuster(weight=1.06)],
        trace=[],
        floor=4.5,
        ceiling=25367.6,
    )


@dataclass
class RetentionRecordView:
    """How screens and exports show a retention record."""

    code: str
    name: str
    freshness_hours: str
    rate_text: str
    checksum: str
    created_at_text: str
    attempts: str
    currency: str
    status_label: str


def to_retention_record_view(item: RetentionRecord) -> RetentionRecordView:
    return RetentionRecordView(
        code=item.code,
        name=item.name,
        freshness_hours=str(item.freshness_hours),
        rate_text=format(item.rate, ".2f"),
        checksum=item.checksum,
        created_at_text=str(item.created_at),
        attempts=str(item.attempts),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_retention_record_views(items: list[RetentionRecord]) -> list[RetentionRecordView]:
    views: list[RetentionRecordView] = []
    for item in items:
        views.append(to_retention_record_view(item))
    return views


def sum_retention_record_view(view: RetentionRecordView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_rate = float(view.rate_text)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_freshness_hours) + parsed_rate + float(parsed_created_at)


@dataclass
class RetentionRecordCoordinator:
    """Moves retention records through their life cycle and keeps a journal of what it did."""

    store: RetentionRecordStore
    validator: RetentionRecordValidator
    clock: Clock
    journal: list[str]
    engine: RetentionRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention record {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionRecordStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionRecordStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention record {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_retention_record_coordinator(store: RetentionRecordStore, clock: Clock) -> RetentionRecordCoordinator:
    return RetentionRecordCoordinator(
        store=store,
        validator=default_retention_record_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_record_engine(),
    )


def retention_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def retention_record_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_retention_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
