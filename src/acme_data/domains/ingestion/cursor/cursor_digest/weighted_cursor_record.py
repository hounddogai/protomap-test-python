"""Weighted cursor records: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class WeightedCursorRecordStatus(StrEnum):
    """Where a weighted cursor record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedCursorRecord:
    """The record of a weighted cursor record and its current status."""

    code: str
    label: str
    contact_email: str
    capacity: int
    weight: float
    status: WeightedCursorRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCursorRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedCursorRecordStatus) -> bool:
        match self.status:
            case WeightedCursorRecordStatus.OPEN:
                return next_ == WeightedCursorRecordStatus.REOPENED
            case WeightedCursorRecordStatus.IN_REVIEW:
                return next_ == WeightedCursorRecordStatus.REOPENED or next_ == WeightedCursorRecordStatus.ARCHIVED
            case WeightedCursorRecordStatus.RESOLVED:
                match next_:
                    case WeightedCursorRecordStatus.REOPENED | WeightedCursorRecordStatus.ARCHIVED:
                        return True
                return False
            case WeightedCursorRecordStatus.REOPENED:
                return next_ == WeightedCursorRecordStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedCursorRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cursor record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.capacity) + self.weight, 2)

    def copy(self) -> WeightedCursorRecord:
        return WeightedCursorRecord(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            capacity=self.capacity,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_cursor_record(code: str, label: str) -> WeightedCursorRecord:
    """Starts a weighted cursor record in status open."""
    return WeightedCursorRecord(
        code=code,
        label=label,
        contact_email="",
        capacity=0,
        weight=0.0,
        status=WeightedCursorRecordStatus.OPEN,
    )


class WeightedCursorRecordStore(Protocol):
    """Keeps weighted cursor records by code."""

    def find(self, code: str) -> WeightedCursorRecord | None: ...

    def save(self, item: WeightedCursorRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCursorRecord]: ...


@dataclass
class MemoryWeightedCursorRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCursorRecord]
    order: list[str]

    def find(self, code: str) -> WeightedCursorRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCursorRecord) -> None:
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

    def list(self) -> list[WeightedCursorRecord]:
        out: list[WeightedCursorRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cursor_record_store() -> WeightedCursorRecordStore:
    return MemoryWeightedCursorRecordStore(items={}, order=[])


@dataclass
class CachedWeightedCursorRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCursorRecordStore
    entries: dict[str, WeightedCursorRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCursorRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCursorRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCursorRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCursorRecord]:
        return self.inner.list()


def new_cached_weighted_cursor_record_store(
    inner: MemoryWeightedCursorRecordStore,
    ttl: int,
    clock: Clock,
) -> WeightedCursorRecordStore:
    return CachedWeightedCursorRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCursorRecordQuery:
    """Selects weighted cursor records. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCursorRecord) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCursorRecord]) -> list[WeightedCursorRecord]:
        matched: list[WeightedCursorRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cursor_records(
    store: WeightedCursorRecordStore,
    query: WeightedCursorRecordQuery,
) -> list[WeightedCursorRecord]:
    return query.apply(store.list())


@dataclass
class WeightedCursorRecordView:
    """How screens and exports show a weighted cursor record."""

    code_text: str
    label: str
    contact_email_text: str
    capacity: str
    weight: str
    status_label: str


def to_weighted_cursor_record_view(item: WeightedCursorRecord) -> WeightedCursorRecordView:
    return WeightedCursorRecordView(
        code_text=item.code,
        label=item.label,
        contact_email_text=item.contact_email,
        capacity=str(item.capacity),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_cursor_record_views(items: list[WeightedCursorRecord]) -> list[WeightedCursorRecordView]:
    views: list[WeightedCursorRecordView] = []
    for item in items:
        views.append(to_weighted_cursor_record_view(item))
    return views


def sum_weighted_cursor_record_view(view: WeightedCursorRecordView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_weight = float(view.weight)
    return float(parsed_capacity) + parsed_weight


def normalize_weighted_cursor_record_code(code: str) -> str:
    """Puts a weighted cursor record code in its canonical WCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCR-"):
        return clean
    return f"WCR-{clean.replace(' ', '-')}"


def classify_weighted_cursor_record(score: float) -> str:
    """Names the band a weighted cursor record score falls in."""
    if score < 27.2:
        return "elevated"
    if score < 98.3:
        return "watch"
    return "ok"
