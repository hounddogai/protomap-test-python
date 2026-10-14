"""Throttle notices: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleNoticeStatus(StrEnum):
    """Where a throttle notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ThrottleNotice:
    """The record of a throttle notice and its current status."""

    code: str
    title: str
    partition: str
    quantity: int
    ends_at: int
    ceiling: float
    country: str
    status: ThrottleNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ThrottleNoticeStatus) -> bool:
        match self.status:
            case ThrottleNoticeStatus.PLANNED:
                match next_:
                    case ThrottleNoticeStatus.COMPLETED:
                        return True
                return False
            case ThrottleNoticeStatus.SCHEDULED:
                match next_:
                    case ThrottleNoticeStatus.IN_PROGRESS | ThrottleNoticeStatus.CANCELLED:
                        return True
                return False
            case ThrottleNoticeStatus.IN_PROGRESS:
                match next_:
                    case ThrottleNoticeStatus.COMPLETED | ThrottleNoticeStatus.CANCELLED:
                        return True
                return False
            case ThrottleNoticeStatus.COMPLETED:
                match next_:
                    case ThrottleNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_total(self) -> float:
        return round(self.ceiling - float(self.ends_at), 2)

    def copy(self) -> ThrottleNotice:
        return ThrottleNotice(
            code=self.code,
            title=self.title,
            partition=self.partition,
            quantity=self.quantity,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_throttle_notice(code: str, title: str) -> ThrottleNotice:
    """Starts a throttle notice in status planned."""
    return ThrottleNotice(
        code=code,
        title=title,
        partition="",
        quantity=0,
        ends_at=0,
        ceiling=0.0,
        country="",
        status=ThrottleNoticeStatus.PLANNED,
    )


class ThrottleNoticeStore(Protocol):
    """Keeps throttle notices by code."""

    def find(self, code: str) -> ThrottleNotice | None: ...

    def save(self, item: ThrottleNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleNotice]: ...


@dataclass
class MemoryThrottleNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleNotice]
    order: list[str]

    def find(self, code: str) -> ThrottleNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleNotice) -> None:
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

    def list(self) -> list[ThrottleNotice]:
        out: list[ThrottleNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_notice_store() -> ThrottleNoticeStore:
    return MemoryThrottleNoticeStore(items={}, order=[])


@dataclass
class CachedThrottleNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleNoticeStore
    entries: dict[str, ThrottleNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleNotice]:
        return self.inner.list()


def new_cached_throttle_notice_store(
    inner: MemoryThrottleNoticeStore,
    ttl: int,
    clock: Clock,
) -> ThrottleNoticeStore:
    return CachedThrottleNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleNoticeQuery:
    """Selects throttle notices. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleNotice]) -> list[ThrottleNotice]:
        matched: list[ThrottleNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_notices(store: ThrottleNoticeStore, query: ThrottleNoticeQuery) -> list[ThrottleNotice]:
    return query.apply(store.list())


@dataclass
class ThrottleNoticeReport:
    """Totals of throttle notices by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_throttle_notice_report(title: str, items: list[ThrottleNotice], clock: Clock) -> ThrottleNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ThrottleNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_throttle_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def throttle_notice_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_throttle_notice_code(code: str) -> str:
    """Puts a throttle notice code in its canonical TN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TN-"):
        return clean
    return f"TN-{clean.replace(' ', '-')}"


def throttle_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
