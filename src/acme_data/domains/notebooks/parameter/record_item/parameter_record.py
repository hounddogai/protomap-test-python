"""Parameter records: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ParameterRecordStatus(StrEnum):
    """Where a parameter record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterRecord:
    """A parameter record as the parameter team keeps it."""

    code: str
    label: str
    expires_at: int
    margin: float
    amount: float
    drift: float
    country: str
    capacity: int
    ratio: float
    status: ParameterRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterRecordStatus) -> bool:
        match self.status:
            case ParameterRecordStatus.REQUESTED:
                return next_ == ParameterRecordStatus.EXPIRED
            case ParameterRecordStatus.GRANTED:
                match next_:
                    case ParameterRecordStatus.REVOKED | ParameterRecordStatus.EXPIRED:
                        return True
                return False
            case ParameterRecordStatus.REVOKED:
                match next_:
                    case ParameterRecordStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.expires_at) - self.margin, 2)

    def copy(self) -> ParameterRecord:
        return ParameterRecord(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            margin=self.margin,
            amount=self.amount,
            drift=self.drift,
            country=self.country,
            capacity=self.capacity,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_parameter_record(code: str, label: str) -> ParameterRecord:
    """Starts a parameter record in status requested."""
    return ParameterRecord(
        code=code,
        label=label,
        expires_at=0,
        margin=0.0,
        amount=0.0,
        drift=0.0,
        country="",
        capacity=0,
        ratio=0.0,
        status=ParameterRecordStatus.REQUESTED,
    )


class ParameterRecordStore(Protocol):
    """Keeps parameter records by code."""

    def find(self, code: str) -> ParameterRecord | None: ...

    def save(self, item: ParameterRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterRecord]: ...


@dataclass
class MemoryParameterRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterRecord]
    order: list[str]

    def find(self, code: str) -> ParameterRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterRecord) -> None:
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

    def list(self) -> list[ParameterRecord]:
        out: list[ParameterRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_record_store() -> ParameterRecordStore:
    return MemoryParameterRecordStore(items={}, order=[])


@dataclass
class CachedParameterRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterRecordStore
    entries: dict[str, ParameterRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterRecord]:
        return self.inner.list()


def new_cached_parameter_record_store(
    inner: MemoryParameterRecordStore,
    ttl: int,
    clock: Clock,
) -> ParameterRecordStore:
    return CachedParameterRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterRecordQuery:
    """Selects parameter records. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterRecord) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterRecord]) -> list[ParameterRecord]:
        matched: list[ParameterRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_records(store: ParameterRecordStore, query: ParameterRecordQuery) -> list[ParameterRecord]:
    return query.apply(store.list())


@dataclass
class ParameterRecordView:
    """How screens and exports show a parameter record."""

    code: str
    label: str
    expires_at: str
    margin: str
    amount_text: str
    drift: str
    country: str
    capacity: str
    ratio: str
    status_label: str


def to_parameter_record_view(item: ParameterRecord) -> ParameterRecordView:
    return ParameterRecordView(
        code=truncate(item.code, 64),
        label=item.label,
        expires_at=str(item.expires_at),
        margin=format(item.margin, ".2f"),
        amount_text=format(item.amount, ".2f"),
        drift=format(item.drift, ".2f"),
        country=item.country,
        capacity=str(item.capacity),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_record_views(items: list[ParameterRecord]) -> list[ParameterRecordView]:
    views: list[ParameterRecordView] = []
    for item in items:
        views.append(to_parameter_record_view(item))
    return views


def sum_parameter_record_view(view: ParameterRecordView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_margin = float(view.margin)
    parsed_amount = float(view.amount_text)
    return float(parsed_expires_at) + parsed_margin + parsed_amount


def normalize_parameter_record_code(code: str) -> str:
    """Puts a parameter record code in its canonical PR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PR-"):
        return clean
    return f"PR-{clean.replace(' ', '-')}"


def merge_parameter_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_parameter_record(score: float) -> str:
    """Names the band a parameter record score falls in."""
    if score < 25.6:
        return "critical"
    if score < 77.4:
        return "ok"
    return "minimal"
