"""Lenient expectation records: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LenientExpectationRecordStatus(StrEnum):
    """Where a lenient expectation record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientExpectationRecord:
    """A lenient expectation record as the expectation team keeps it."""

    code: str
    label: str
    segment: str
    partition: str
    amount: float
    status: LenientExpectationRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientExpectationRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientExpectationRecordStatus) -> bool:
        match self.status:
            case LenientExpectationRecordStatus.DRAFT:
                match next_:
                    case LenientExpectationRecordStatus.PENDING | LenientExpectationRecordStatus.SUSPENDED:
                        return True
                return False
            case LenientExpectationRecordStatus.PENDING:
                return next_ == LenientExpectationRecordStatus.ACTIVE or next_ == LenientExpectationRecordStatus.SUSPENDED
            case LenientExpectationRecordStatus.ACTIVE:
                return next_ == LenientExpectationRecordStatus.CLOSED
            case LenientExpectationRecordStatus.SUSPENDED:
                match next_:
                    case LenientExpectationRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientExpectationRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient expectation record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient expectation record'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> LenientExpectationRecord:
        return LenientExpectationRecord(
            code=self.code,
            label=self.label,
            segment=self.segment,
            partition=self.partition,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_expectation_record(code: str, label: str) -> LenientExpectationRecord:
    """Starts a lenient expectation record in status draft."""
    return LenientExpectationRecord(
        code=code,
        label=label,
        segment="",
        partition="",
        amount=0.0,
        status=LenientExpectationRecordStatus.DRAFT,
    )


class LenientExpectationRecordStore(Protocol):
    """Keeps lenient expectation records by code."""

    def find(self, code: str) -> LenientExpectationRecord | None: ...

    def save(self, item: LenientExpectationRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientExpectationRecord]: ...


@dataclass
class MemoryLenientExpectationRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientExpectationRecord]
    order: list[str]

    def find(self, code: str) -> LenientExpectationRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientExpectationRecord) -> None:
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

    def list(self) -> list[LenientExpectationRecord]:
        out: list[LenientExpectationRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_expectation_record_store() -> LenientExpectationRecordStore:
    return MemoryLenientExpectationRecordStore(items={}, order=[])


@dataclass
class CachedLenientExpectationRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientExpectationRecordStore
    entries: dict[str, LenientExpectationRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientExpectationRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientExpectationRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientExpectationRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientExpectationRecord]:
        return self.inner.list()


def new_cached_lenient_expectation_record_store(
    inner: MemoryLenientExpectationRecordStore,
    ttl: int,
    clock: Clock,
) -> LenientExpectationRecordStore:
    return CachedLenientExpectationRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientExpectationRecordQuery:
    """Selects lenient expectation records. Empty fields match all."""

    segment: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientExpectationRecord) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientExpectationRecord]) -> list[LenientExpectationRecord]:
        matched: list[LenientExpectationRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_expectation_records(
    store: LenientExpectationRecordStore,
    query: LenientExpectationRecordQuery,
) -> list[LenientExpectationRecord]:
    return query.apply(store.list())


@dataclass
class LenientExpectationRecordView:
    """How screens and exports show a lenient expectation record."""

    code: str
    label: str
    segment: str
    partition: str
    amount: str
    status_label: str


def to_lenient_expectation_record_view(item: LenientExpectationRecord) -> LenientExpectationRecordView:
    return LenientExpectationRecordView(
        code=item.code,
        label=item.label,
        segment=item.segment,
        partition=truncate(item.partition, 64),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_expectation_record_views(
    items: list[LenientExpectationRecord],
) -> list[LenientExpectationRecordView]:
    views: list[LenientExpectationRecordView] = []
    for item in items:
        views.append(to_lenient_expectation_record_view(item))
    return views


def sum_lenient_expectation_record_view(view: LenientExpectationRecordView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def lenient_expectation_record_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def lenient_expectation_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
