"""Capped view records: the record, its validation rules, stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class CappedViewRecordStatus(StrEnum):
    """Where a capped view record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedViewRecord:
    """The record of a capped view record and its current status."""

    code: str
    name: str
    ends_at: int
    accuracy: float
    ratio: float
    threshold: float
    label: str
    discount: float
    maximum: float
    row_count: int
    channel: str
    status: CappedViewRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedViewRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedViewRecordStatus) -> bool:
        match self.status:
            case CappedViewRecordStatus.PROPOSED:
                match next_:
                    case CappedViewRecordStatus.REJECTED:
                        return True
                return False
            case CappedViewRecordStatus.APPROVED:
                return next_ == CappedViewRecordStatus.REJECTED
            case CappedViewRecordStatus.REJECTED:
                return next_ == CappedViewRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedViewRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped view record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'capped view record'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.discount + self.maximum, 2)

    def copy(self) -> CappedViewRecord:
        return CappedViewRecord(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            accuracy=self.accuracy,
            ratio=self.ratio,
            threshold=self.threshold,
            label=self.label,
            discount=self.discount,
            maximum=self.maximum,
            row_count=self.row_count,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_view_record(code: str, name: str) -> CappedViewRecord:
    """Starts a capped view record in status proposed."""
    return CappedViewRecord(
        code=code,
        name=name,
        ends_at=0,
        accuracy=0.0,
        ratio=0.0,
        threshold=0.0,
        label="",
        discount=0.0,
        maximum=0.0,
        row_count=0,
        channel="",
        status=CappedViewRecordStatus.PROPOSED,
    )


class CappedViewRecordRule(Protocol):
    """A rule a capped view record must pass. Check returns its problems, or none."""

    def check(self, item: CappedViewRecord) -> list[str]: ...


@dataclass
class CappedViewRecordThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CappedViewRecord) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedViewRecordChannelLengthRule:
    max_length: int

    def check(self, item: CappedViewRecord) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedViewRecordCodePrefixRule:
    prefix: str

    def check(self, item: CappedViewRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedViewRecordRequiredLabelRule:
    message: str

    def check(self, item: CappedViewRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedViewRecordValidator:
    """Runs every rule of a capped view record."""

    rules: list[CappedViewRecordRule]

    def validate(self, item: CappedViewRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedViewRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedViewRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_view_record_validator() -> CappedViewRecordValidator:
    return CappedViewRecordValidator(
        rules=[CappedViewRecordThresholdRangeRule(min=6.4, max=3851.0), CappedViewRecordChannelLengthRule(max_length=255), CappedViewRecordCodePrefixRule(prefix="X"), CappedViewRecordRequiredLabelRule(message="capped view record needs a value")],
    )


class CappedViewRecordStore(Protocol):
    """Keeps capped view records by code."""

    def find(self, code: str) -> CappedViewRecord | None: ...

    def save(self, item: CappedViewRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedViewRecord]: ...


@dataclass
class MemoryCappedViewRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedViewRecord]
    order: list[str]

    def find(self, code: str) -> CappedViewRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedViewRecord) -> None:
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

    def list(self) -> list[CappedViewRecord]:
        out: list[CappedViewRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_view_record_store() -> CappedViewRecordStore:
    return MemoryCappedViewRecordStore(items={}, order=[])


@dataclass
class CachedCappedViewRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedViewRecordStore
    entries: dict[str, CappedViewRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedViewRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedViewRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedViewRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedViewRecord]:
        return self.inner.list()


def new_cached_capped_view_record_store(
    inner: MemoryCappedViewRecordStore,
    ttl: int,
    clock: Clock,
) -> CappedViewRecordStore:
    return CachedCappedViewRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedViewRecordQuery:
    """Selects capped view records. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedViewRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedViewRecord]) -> list[CappedViewRecord]:
        matched: list[CappedViewRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_view_records(store: CappedViewRecordStore, query: CappedViewRecordQuery) -> list[CappedViewRecord]:
    return query.apply(store.list())


def capped_view_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_capped_view_record(score: float) -> str:
    """Names the band a capped view record score falls in."""
    if score < 7.8:
        return "watch"
    if score < 56.7:
        return "critical"
    if score < 83.8:
        return "elevated"
    return "medium"


def merge_capped_view_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_view_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57482.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57482.0:
            break
        spent += amount
        accepted += 1
    return accepted
