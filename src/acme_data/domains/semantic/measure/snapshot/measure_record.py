"""Measure records: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureRecordStatus(StrEnum):
    """Where a measure record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MeasureRecord:
    """A measure record as the measure team keeps it."""

    code: str
    name: str
    duration_minutes: int
    approved: bool
    row_count: int
    ends_at: int
    description: str
    status: MeasureRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MeasureRecordStatus) -> bool:
        match self.status:
            case MeasureRecordStatus.PROPOSED:
                match next_:
                    case MeasureRecordStatus.WITHDRAWN:
                        return True
                return False
            case MeasureRecordStatus.APPROVED:
                match next_:
                    case MeasureRecordStatus.WITHDRAWN:
                        return True
                return False
            case MeasureRecordStatus.REJECTED:
                match next_:
                    case MeasureRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.row_count) * float(self.duration_minutes), 2)

    def copy(self) -> MeasureRecord:
        return MeasureRecord(
            code=self.code,
            name=self.name,
            duration_minutes=self.duration_minutes,
            approved=self.approved,
            row_count=self.row_count,
            ends_at=self.ends_at,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_measure_record(code: str, name: str) -> MeasureRecord:
    """Starts a measure record in status proposed."""
    return MeasureRecord(
        code=code,
        name=name,
        duration_minutes=0,
        approved=False,
        row_count=0,
        ends_at=0,
        description="",
        status=MeasureRecordStatus.PROPOSED,
    )


class MeasureRecordRule(Protocol):
    """A rule a measure record must pass. Check returns its problems, or none."""

    def check(self, item: MeasureRecord) -> list[str]: ...


@dataclass
class MeasureRecordAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: MeasureRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is inconsistent"]
        return []


@dataclass
class MeasureRecordApprovedGuardRule:
    limit: int

    def check(self, item: MeasureRecord) -> list[str]:
        if item.approved and item.duration_minutes > self.limit:
            return [f"duration minutes {item.duration_minutes} exceeds {self.limit} while approved"]
        return []


@dataclass
class MeasureRecordRequiredNameRule:
    message: str

    def check(self, item: MeasureRecord) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureRecordNameLengthRule:
    max_length: int

    def check(self, item: MeasureRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureRecordDescriptionLengthRule:
    max_length: int

    def check(self, item: MeasureRecord) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureRecordValidator:
    """Runs every rule of a measure record."""

    rules: list[MeasureRecordRule]

    def validate(self, item: MeasureRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_record_validator() -> MeasureRecordValidator:
    return MeasureRecordValidator(
        rules=[MeasureRecordAllowedDescriptionRule(allowed=["adaptive"]), MeasureRecordApprovedGuardRule(limit=64), MeasureRecordRequiredNameRule(message="measure record needs an entry"), MeasureRecordNameLengthRule(max_length=64), MeasureRecordDescriptionLengthRule(max_length=86400)],
    )


class MeasureRecordStore(Protocol):
    """Keeps measure records by code."""

    def find(self, code: str) -> MeasureRecord | None: ...

    def save(self, item: MeasureRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureRecord]: ...


@dataclass
class MemoryMeasureRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureRecord]
    order: list[str]

    def find(self, code: str) -> MeasureRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureRecord) -> None:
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

    def list(self) -> list[MeasureRecord]:
        out: list[MeasureRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_record_store() -> MeasureRecordStore:
    return MemoryMeasureRecordStore(items={}, order=[])


@dataclass
class CachedMeasureRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureRecordStore
    entries: dict[str, MeasureRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureRecord]:
        return self.inner.list()


def new_cached_measure_record_store(inner: MemoryMeasureRecordStore, ttl: int, clock: Clock) -> MeasureRecordStore:
    return CachedMeasureRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureRecordQuery:
    """Selects measure records. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureRecord]) -> list[MeasureRecord]:
        matched: list[MeasureRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_records(store: MeasureRecordStore, query: MeasureRecordQuery) -> list[MeasureRecord]:
    return query.apply(store.list())


@dataclass
class MeasureRecordReport:
    """Totals of measure records by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_measure_record_report(title: str, items: list[MeasureRecord], clock: Clock) -> MeasureRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return MeasureRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureRecordWorkflow:
    """Moves measure records through their life cycle and keeps a journal of what it did."""

    store: MeasureRecordStore
    validator: MeasureRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure record {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_measure_record_workflow(store: MeasureRecordStore, clock: Clock) -> MeasureRecordWorkflow:
    return MeasureRecordWorkflow(store=store, validator=default_measure_record_validator(), clock=clock, journal=[])


def measure_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_measure_record(score: float) -> str:
    """Names the band a measure record score falls in."""
    if score < 33.2:
        return "minimal"
    if score < 48.1:
        return "watch"
    if score < 56.7:
        return "low"
    return "high"
