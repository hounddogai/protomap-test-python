"""Legacy backfill records: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyBackfillRecordStatus(StrEnum):
    """Where a legacy backfill record is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyBackfillRecord:
    """One legacy backfill record, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    partition: str
    cost: float
    locale: str
    status: LegacyBackfillRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBackfillRecordStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyBackfillRecordStatus) -> bool:
        match self.status:
            case LegacyBackfillRecordStatus.PLANNED:
                match next_:
                    case LegacyBackfillRecordStatus.IN_PROGRESS | LegacyBackfillRecordStatus.CANCELLED:
                        return True
                return False
            case LegacyBackfillRecordStatus.SCHEDULED:
                match next_:
                    case LegacyBackfillRecordStatus.COMPLETED | LegacyBackfillRecordStatus.CANCELLED:
                        return True
                return False
            case LegacyBackfillRecordStatus.IN_PROGRESS:
                match next_:
                    case LegacyBackfillRecordStatus.CANCELLED:
                        return True
                return False
            case LegacyBackfillRecordStatus.COMPLETED:
                return next_ == LegacyBackfillRecordStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyBackfillRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy backfill record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy backfill record'} {self.code}"

    def net_load(self) -> float:
        return round(self.threshold * self.cost, 2)

    def copy(self) -> LegacyBackfillRecord:
        return LegacyBackfillRecord(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            partition=self.partition,
            cost=self.cost,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_backfill_record(code: str, title: str) -> LegacyBackfillRecord:
    """Starts a legacy backfill record in status planned."""
    return LegacyBackfillRecord(
        code=code,
        title=title,
        threshold=0.0,
        partition="",
        cost=0.0,
        locale="",
        status=LegacyBackfillRecordStatus.PLANNED,
    )


class LegacyBackfillRecordStore(Protocol):
    """Keeps legacy backfill records by code."""

    def find(self, code: str) -> LegacyBackfillRecord | None: ...

    def save(self, item: LegacyBackfillRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyBackfillRecord]: ...


@dataclass
class MemoryLegacyBackfillRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyBackfillRecord]
    order: list[str]

    def find(self, code: str) -> LegacyBackfillRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyBackfillRecord) -> None:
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

    def list(self) -> list[LegacyBackfillRecord]:
        out: list[LegacyBackfillRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_backfill_record_store() -> LegacyBackfillRecordStore:
    return MemoryLegacyBackfillRecordStore(items={}, order=[])


@dataclass
class CachedLegacyBackfillRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyBackfillRecordStore
    entries: dict[str, LegacyBackfillRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyBackfillRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyBackfillRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyBackfillRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyBackfillRecord]:
        return self.inner.list()


def new_cached_legacy_backfill_record_store(
    inner: MemoryLegacyBackfillRecordStore,
    ttl: int,
    clock: Clock,
) -> LegacyBackfillRecordStore:
    return CachedLegacyBackfillRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyBackfillRecordQuery:
    """Selects legacy backfill records. Empty fields match all."""

    locale: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyBackfillRecord) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyBackfillRecord]) -> list[LegacyBackfillRecord]:
        matched: list[LegacyBackfillRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_backfill_records(
    store: LegacyBackfillRecordStore,
    query: LegacyBackfillRecordQuery,
) -> list[LegacyBackfillRecord]:
    return query.apply(store.list())


@dataclass
class LegacyBackfillRecordView:
    """How screens and exports show a legacy backfill record."""

    code_text: str
    title: str
    threshold: str
    partition: str
    cost_text: str
    locale: str
    status_label: str


def to_legacy_backfill_record_view(item: LegacyBackfillRecord) -> LegacyBackfillRecordView:
    return LegacyBackfillRecordView(
        code_text=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        partition=truncate(item.partition, 40),
        cost_text=format(item.cost, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_backfill_record_views(items: list[LegacyBackfillRecord]) -> list[LegacyBackfillRecordView]:
    views: list[LegacyBackfillRecordView] = []
    for item in items:
        views.append(to_legacy_backfill_record_view(item))
    return views


def sum_legacy_backfill_record_view(view: LegacyBackfillRecordView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_cost = float(view.cost_text)
    return parsed_threshold + parsed_cost


@dataclass
class LegacyBackfillRecordReport:
    """Totals of legacy backfill records by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_legacy_backfill_record_report(
    title: str,
    items: list[LegacyBackfillRecord],
    clock: Clock,
) -> LegacyBackfillRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return LegacyBackfillRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_backfill_record_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def legacy_backfill_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
