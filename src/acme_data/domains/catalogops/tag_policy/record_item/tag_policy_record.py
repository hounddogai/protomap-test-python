"""Tag policy records: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyRecordStatus(StrEnum):
    """Where a tag policy record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TagPolicyRecord:
    """One tag policy record, with what the planners need to act on it."""

    code: str
    title: str
    attempts: int
    segment: str
    timezone: str
    ends_at: int
    column: str
    status: TagPolicyRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyRecordStatus) -> bool:
        match self.status:
            case TagPolicyRecordStatus.IDLE:
                match next_:
                    case TagPolicyRecordStatus.DRAINING:
                        return True
                return False
            case TagPolicyRecordStatus.WARMING:
                return next_ == TagPolicyRecordStatus.READY or next_ == TagPolicyRecordStatus.DRAINING
            case TagPolicyRecordStatus.READY:
                match next_:
                    case TagPolicyRecordStatus.STOPPED:
                        return True
                return False
            case TagPolicyRecordStatus.DRAINING:
                match next_:
                    case TagPolicyRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.ends_at) + float(self.attempts), 2)

    def copy(self) -> TagPolicyRecord:
        return TagPolicyRecord(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            segment=self.segment,
            timezone=self.timezone,
            ends_at=self.ends_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tag_policy_record(code: str, title: str) -> TagPolicyRecord:
    """Starts a tag policy record in status idle."""
    return TagPolicyRecord(
        code=code,
        title=title,
        attempts=0,
        segment="",
        timezone="",
        ends_at=0,
        column="",
        status=TagPolicyRecordStatus.IDLE,
    )


class TagPolicyRecordRule(Protocol):
    """A rule a tag policy record must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyRecord) -> list[str]: ...


@dataclass
class TagPolicyRecordRequiredSegmentRule:
    message: str

    def check(self, item: TagPolicyRecord) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyRecordTimezoneLengthRule:
    max_length: int

    def check(self, item: TagPolicyRecord) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyRecordSegmentLengthRule:
    max_length: int

    def check(self, item: TagPolicyRecord) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyRecordAllowedColumnRule:
    allowed: list[str]

    def check(self, item: TagPolicyRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is out of range"]
        return []


@dataclass
class TagPolicyRecordValidator:
    """Runs every rule of a tag policy record."""

    rules: list[TagPolicyRecordRule]

    def validate(self, item: TagPolicyRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_record_validator() -> TagPolicyRecordValidator:
    return TagPolicyRecordValidator(
        rules=[TagPolicyRecordRequiredSegmentRule(message="tag policy record needs a value"), TagPolicyRecordTimezoneLengthRule(max_length=120), TagPolicyRecordSegmentLengthRule(max_length=32), TagPolicyRecordAllowedColumnRule(allowed=["scheduled", "tiered", "tiered"])],
    )


class TagPolicyRecordStore(Protocol):
    """Keeps tag policy records by code."""

    def find(self, code: str) -> TagPolicyRecord | None: ...

    def save(self, item: TagPolicyRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyRecord]: ...


@dataclass
class MemoryTagPolicyRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyRecord]
    order: list[str]

    def find(self, code: str) -> TagPolicyRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyRecord) -> None:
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

    def list(self) -> list[TagPolicyRecord]:
        out: list[TagPolicyRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_record_store() -> TagPolicyRecordStore:
    return MemoryTagPolicyRecordStore(items={}, order=[])


@dataclass
class CachedTagPolicyRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyRecordStore
    entries: dict[str, TagPolicyRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyRecord]:
        return self.inner.list()


def new_cached_tag_policy_record_store(
    inner: MemoryTagPolicyRecordStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyRecordStore:
    return CachedTagPolicyRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyRecordQuery:
    """Selects tag policy records. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyRecord]) -> list[TagPolicyRecord]:
        matched: list[TagPolicyRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_records(store: TagPolicyRecordStore, query: TagPolicyRecordQuery) -> list[TagPolicyRecord]:
    return query.apply(store.list())


@dataclass
class TagPolicyRecordView:
    """How screens and exports show a tag policy record."""

    code: str
    title: str
    attempts: str
    segment: str
    timezone: str
    ends_at: str
    column: str
    status_label: str


def to_tag_policy_record_view(item: TagPolicyRecord) -> TagPolicyRecordView:
    return TagPolicyRecordView(
        code=item.code,
        title=truncate(item.title, 80),
        attempts=str(item.attempts),
        segment=item.segment,
        timezone=item.timezone,
        ends_at=str(item.ends_at),
        column=truncate(item.column, 40),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_record_views(items: list[TagPolicyRecord]) -> list[TagPolicyRecordView]:
    views: list[TagPolicyRecordView] = []
    for item in items:
        views.append(to_tag_policy_record_view(item))
    return views


def sum_tag_policy_record_view(view: TagPolicyRecordView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_attempts) + float(parsed_ends_at)


@dataclass
class TagPolicyRecordReport:
    """Totals of tag policy records by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_tag_policy_record_report(title: str, items: list[TagPolicyRecord], clock: Clock) -> TagPolicyRecordReport:
    groups: dict[str, list[TagPolicyRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return TagPolicyRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicyRecordCoordinator:
    """Moves tag policy records through their life cycle and keeps a journal of what it did."""

    store: TagPolicyRecordStore
    validator: TagPolicyRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy record {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyRecordStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyRecordStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_tag_policy_record_coordinator(store: TagPolicyRecordStore, clock: Clock) -> TagPolicyRecordCoordinator:
    return TagPolicyRecordCoordinator(
        store=store,
        validator=default_tag_policy_record_validator(),
        clock=clock,
        journal=[],
    )


def merge_tag_policy_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tag_policy_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def tag_policy_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tag_policy_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
