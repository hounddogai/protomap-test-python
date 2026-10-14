"""Dimension records: the record, its stores, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_score.primary_query_plan_record import (
    primary_query_plan_record_weight,
)
from acme_data.domains.semantic.query_plan.plan_score.query_plan_segment import QueryPlanSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionRecordStatus(StrEnum):
    """Where a dimension record is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DimensionRecord:
    """A dimension record. Its code is unique within a tenant."""

    code: str
    title: str
    checksum: str
    notes: str
    drift: float
    region: str
    status: DimensionRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionRecordStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DimensionRecordStatus) -> bool:
        match self.status:
            case DimensionRecordStatus.DRAFT:
                match next_:
                    case DimensionRecordStatus.PENDING | DimensionRecordStatus.CLOSED:
                        return True
                return False
            case DimensionRecordStatus.PENDING:
                match next_:
                    case DimensionRecordStatus.SUSPENDED:
                        return True
                return False
            case DimensionRecordStatus.ACTIVE:
                match next_:
                    case DimensionRecordStatus.SUSPENDED | DimensionRecordStatus.CLOSED:
                        return True
                return False
            case DimensionRecordStatus.SUSPENDED:
                match next_:
                    case DimensionRecordStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> DimensionRecord:
        return DimensionRecord(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            notes=self.notes,
            drift=self.drift,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_dimension_record(code: str, title: str) -> DimensionRecord:
    """Starts a dimension record in status draft."""
    return DimensionRecord(
        code=code,
        title=title,
        checksum="",
        notes="",
        drift=0.0,
        region="",
        status=DimensionRecordStatus.DRAFT,
    )


class DimensionRecordStore(Protocol):
    """Keeps dimension records by code."""

    def find(self, code: str) -> DimensionRecord | None: ...

    def save(self, item: DimensionRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionRecord]: ...


@dataclass
class MemoryDimensionRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionRecord]
    order: list[str]

    def find(self, code: str) -> DimensionRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionRecord) -> None:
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

    def list(self) -> list[DimensionRecord]:
        out: list[DimensionRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_record_store() -> DimensionRecordStore:
    return MemoryDimensionRecordStore(items={}, order=[])


@dataclass
class CachedDimensionRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionRecordStore
    entries: dict[str, DimensionRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionRecord]:
        return self.inner.list()


def new_cached_dimension_record_store(
    inner: MemoryDimensionRecordStore,
    ttl: int,
    clock: Clock,
) -> DimensionRecordStore:
    return CachedDimensionRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionRecordQuery:
    """Selects dimension records. Empty fields match all."""

    region: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionRecord) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionRecord]) -> list[DimensionRecord]:
        matched: list[DimensionRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_records(store: DimensionRecordStore, query: DimensionRecordQuery) -> list[DimensionRecord]:
    return query.apply(store.list())


@dataclass
class DimensionRecordView:
    """How screens and exports show a dimension record."""

    code: str
    title_text: str
    checksum: str
    notes: str
    drift_text: str
    region: str
    status_label: str


def to_dimension_record_view(item: DimensionRecord) -> DimensionRecordView:
    return DimensionRecordView(
        code=truncate(item.code, 40),
        title_text=item.title,
        checksum=item.checksum,
        notes=truncate(item.notes, 40),
        drift_text=format(item.drift, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_record_views(items: list[DimensionRecord]) -> list[DimensionRecordView]:
    views: list[DimensionRecordView] = []
    for item in items:
        views.append(to_dimension_record_view(item))
    return views


def sum_dimension_record_view(view: DimensionRecordView) -> float:
    parsed_drift = float(view.drift_text)
    return parsed_drift


@dataclass
class DimensionRecordReport:
    """Totals of dimension records by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_dimension_record_report(title: str, items: list[DimensionRecord], clock: Clock) -> DimensionRecordReport:
    groups: dict[str, list[DimensionRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DimensionRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_dimension_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dimension_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87347.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87347.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_query_plan_segments_for_record(items: list[QueryPlanSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_dimension_records_from_segment(items: list[QueryPlanSegment]) -> list[DimensionRecord]:
    out: list[DimensionRecord] = []
    for item in items:
        derived = new_dimension_record(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def settle_dimension_record(item: DimensionRecord) -> float:
    return primary_query_plan_record_weight(7, True)
