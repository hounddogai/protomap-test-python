"""Tiered quarantine batches: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class TieredQuarantineBatchStatus(StrEnum):
    """Where a tiered quarantine batch is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredQuarantineBatch:
    """One tiered quarantine batch, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    sample_rate: float
    timezone: str
    bytes_scanned: int
    model_id: str
    title: str
    grace_days: int
    column: str
    status: TieredQuarantineBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQuarantineBatchStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredQuarantineBatchStatus) -> bool:
        match self.status:
            case TieredQuarantineBatchStatus.PLANNED:
                return next_ == TieredQuarantineBatchStatus.SCHEDULED
            case TieredQuarantineBatchStatus.SCHEDULED:
                return next_ == TieredQuarantineBatchStatus.COMPLETED or next_ == TieredQuarantineBatchStatus.CANCELLED
            case TieredQuarantineBatchStatus.IN_PROGRESS:
                match next_:
                    case TieredQuarantineBatchStatus.COMPLETED | TieredQuarantineBatchStatus.CANCELLED:
                        return True
                return False
            case TieredQuarantineBatchStatus.COMPLETED:
                return next_ == TieredQuarantineBatchStatus.CANCELLED
        return False

    def move_to(self, next_: TieredQuarantineBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered quarantine batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) + float(self.grace_days), 2)

    def copy(self) -> TieredQuarantineBatch:
        return TieredQuarantineBatch(
            code=self.code,
            name=self.name,
            retries=self.retries,
            sample_rate=self.sample_rate,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            model_id=self.model_id,
            title=self.title,
            grace_days=self.grace_days,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_quarantine_batch(code: str, name: str) -> TieredQuarantineBatch:
    """Starts a tiered quarantine batch in status planned."""
    return TieredQuarantineBatch(
        code=code,
        name=name,
        retries=0,
        sample_rate=0.0,
        timezone="",
        bytes_scanned=0,
        model_id="",
        title="",
        grace_days=0,
        column="",
        status=TieredQuarantineBatchStatus.PLANNED,
    )


class TieredQuarantineBatchStore(Protocol):
    """Keeps tiered quarantine batches by code."""

    def find(self, code: str) -> TieredQuarantineBatch | None: ...

    def save(self, item: TieredQuarantineBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQuarantineBatch]: ...


@dataclass
class MemoryTieredQuarantineBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQuarantineBatch]
    order: list[str]

    def find(self, code: str) -> TieredQuarantineBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQuarantineBatch) -> None:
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

    def list(self) -> list[TieredQuarantineBatch]:
        out: list[TieredQuarantineBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_quarantine_batch_store() -> TieredQuarantineBatchStore:
    return MemoryTieredQuarantineBatchStore(items={}, order=[])


@dataclass
class CachedTieredQuarantineBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQuarantineBatchStore
    entries: dict[str, TieredQuarantineBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQuarantineBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQuarantineBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQuarantineBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQuarantineBatch]:
        return self.inner.list()


def new_cached_tiered_quarantine_batch_store(
    inner: MemoryTieredQuarantineBatchStore,
    ttl: int,
    clock: Clock,
) -> TieredQuarantineBatchStore:
    return CachedTieredQuarantineBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQuarantineBatchQuery:
    """Selects tiered quarantine batches. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQuarantineBatch) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQuarantineBatch]) -> list[TieredQuarantineBatch]:
        matched: list[TieredQuarantineBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_quarantine_batches(
    store: TieredQuarantineBatchStore,
    query: TieredQuarantineBatchQuery,
) -> list[TieredQuarantineBatch]:
    return query.apply(store.list())


@dataclass
class TieredQuarantineBatchView:
    """How screens and exports show a tiered quarantine batch."""

    code: str
    name: str
    retries: str
    sample_rate: str
    timezone_text: str
    bytes_scanned: str
    model_id: str
    title: str
    grace_days: str
    column_text: str
    status_label: str


def to_tiered_quarantine_batch_view(item: TieredQuarantineBatch) -> TieredQuarantineBatchView:
    return TieredQuarantineBatchView(
        code=item.code,
        name=item.name,
        retries=str(item.retries),
        sample_rate=format(item.sample_rate, ".2f"),
        timezone_text=item.timezone,
        bytes_scanned=str(item.bytes_scanned),
        model_id=truncate(item.model_id, 120),
        title=truncate(item.title, 40),
        grace_days=str(item.grace_days),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_quarantine_batch_views(items: list[TieredQuarantineBatch]) -> list[TieredQuarantineBatchView]:
    views: list[TieredQuarantineBatchView] = []
    for item in items:
        views.append(to_tiered_quarantine_batch_view(item))
    return views


def sum_tiered_quarantine_batch_view(view: TieredQuarantineBatchView) -> float:
    parsed_retries = int(view.retries)
    parsed_sample_rate = float(view.sample_rate)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_retries) + parsed_sample_rate + float(parsed_bytes_scanned)


def normalize_tiered_quarantine_batch_code(code: str) -> str:
    """Puts a tiered quarantine batch code in its canonical TQB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQB-"):
        return clean
    return f"TQB-{clean.replace(' ', '-')}"


def tiered_quarantine_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tiered_quarantine_batch(score: float) -> str:
    """Names the band a tiered quarantine batch score falls in."""
    if score < 8.6:
        return "low"
    if score < 34.5:
        return "ok"
    return "critical"


def merge_tiered_quarantine_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
