"""Profile records: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileRecordStatus(StrEnum):
    """Where a profile record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileRecord:
    """A profile record as the profile team keeps it."""

    code: str
    title: str
    phone: str
    channel: str
    score: float
    column: str
    margin: float
    updated_at: int
    visible: bool
    starts_at: int
    active: bool
    status: ProfileRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileRecordStatus) -> bool:
        match self.status:
            case ProfileRecordStatus.NEW:
                match next_:
                    case ProfileRecordStatus.RUNNING:
                        return True
                return False
            case ProfileRecordStatus.QUEUED:
                match next_:
                    case ProfileRecordStatus.FAILED:
                        return True
                return False
            case ProfileRecordStatus.RUNNING:
                match next_:
                    case ProfileRecordStatus.DONE | ProfileRecordStatus.FAILED:
                        return True
                return False
            case ProfileRecordStatus.DONE:
                match next_:
                    case ProfileRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'profile record'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.margin * float(self.starts_at), 2)

    def copy(self) -> ProfileRecord:
        return ProfileRecord(
            code=self.code,
            title=self.title,
            phone=self.phone,
            channel=self.channel,
            score=self.score,
            column=self.column,
            margin=self.margin,
            updated_at=self.updated_at,
            visible=self.visible,
            starts_at=self.starts_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_profile_record(code: str, title: str) -> ProfileRecord:
    """Starts a profile record in status new."""
    return ProfileRecord(
        code=code,
        title=title,
        phone="",
        channel="",
        score=0.0,
        column="",
        margin=0.0,
        updated_at=0,
        visible=False,
        starts_at=0,
        active=False,
        status=ProfileRecordStatus.NEW,
    )


class ProfileRecordRule(Protocol):
    """A rule a profile record must pass. Check returns its problems, or none."""

    def check(self, item: ProfileRecord) -> list[str]: ...


@dataclass
class ProfileRecordMarginRangeRule:
    min: float
    max: float

    def check(self, item: ProfileRecord) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileRecordChannelLengthRule:
    max_length: int

    def check(self, item: ProfileRecord) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileRecordScoreRangeRule:
    min: float
    max: float

    def check(self, item: ProfileRecord) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class ProfileRecordRequiredTitleRule:
    message: str

    def check(self, item: ProfileRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileRecordValidator:
    """Runs every rule of a profile record."""

    rules: list[ProfileRecordRule]

    def validate(self, item: ProfileRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_record_validator() -> ProfileRecordValidator:
    return ProfileRecordValidator(
        rules=[ProfileRecordMarginRangeRule(min=6.3, max=2937.6), ProfileRecordChannelLengthRule(max_length=80), ProfileRecordScoreRangeRule(min=7.8, max=232.0), ProfileRecordRequiredTitleRule(message="profile record needs this field")],
    )


class ProfileRecordStore(Protocol):
    """Keeps profile records by code."""

    def find(self, code: str) -> ProfileRecord | None: ...

    def save(self, item: ProfileRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileRecord]: ...


@dataclass
class MemoryProfileRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileRecord]
    order: list[str]

    def find(self, code: str) -> ProfileRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileRecord) -> None:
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

    def list(self) -> list[ProfileRecord]:
        out: list[ProfileRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_record_store() -> ProfileRecordStore:
    return MemoryProfileRecordStore(items={}, order=[])


@dataclass
class CachedProfileRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileRecordStore
    entries: dict[str, ProfileRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileRecord]:
        return self.inner.list()


def new_cached_profile_record_store(inner: MemoryProfileRecordStore, ttl: int, clock: Clock) -> ProfileRecordStore:
    return CachedProfileRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileRecordQuery:
    """Selects profile records. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileRecord]) -> list[ProfileRecord]:
        matched: list[ProfileRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_records(store: ProfileRecordStore, query: ProfileRecordQuery) -> list[ProfileRecord]:
    return query.apply(store.list())


@dataclass
class ProfileRecordReport:
    """Totals of profile records by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_profile_record_report(title: str, items: list[ProfileRecord], clock: Clock) -> ProfileRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ProfileRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def merge_profile_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
