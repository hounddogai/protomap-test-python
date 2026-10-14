"""Adaptive access request entries: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.request.lenient_audit_plan import LenientAuditPlan
from acme_data.domains.governance.audit.request.weighted_audit_forecast import weighted_audit_forecast_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AdaptiveAccessRequestEntryStatus(StrEnum):
    """Where a adaptive access request entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveAccessRequestEntry:
    """A adaptive access request entry as the access request team keeps it."""

    code: str
    label: str
    notes: str
    archived: bool
    null_ratio: float
    status: AdaptiveAccessRequestEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAccessRequestEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAccessRequestEntryStatus) -> bool:
        match self.status:
            case AdaptiveAccessRequestEntryStatus.DRAFT:
                match next_:
                    case AdaptiveAccessRequestEntryStatus.PENDING | AdaptiveAccessRequestEntryStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveAccessRequestEntryStatus.PENDING:
                return next_ == AdaptiveAccessRequestEntryStatus.CLOSED
            case AdaptiveAccessRequestEntryStatus.ACTIVE:
                return next_ == AdaptiveAccessRequestEntryStatus.CLOSED
            case AdaptiveAccessRequestEntryStatus.SUSPENDED:
                match next_:
                    case AdaptiveAccessRequestEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveAccessRequestEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive access request entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.null_ratio

    def copy(self) -> AdaptiveAccessRequestEntry:
        return AdaptiveAccessRequestEntry(
            code=self.code,
            label=self.label,
            notes=self.notes,
            archived=self.archived,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_access_request_entry(code: str, label: str) -> AdaptiveAccessRequestEntry:
    """Starts a adaptive access request entry in status draft."""
    return AdaptiveAccessRequestEntry(
        code=code,
        label=label,
        notes="",
        archived=False,
        null_ratio=0.0,
        status=AdaptiveAccessRequestEntryStatus.DRAFT,
    )


class AdaptiveAccessRequestEntryStore(Protocol):
    """Keeps adaptive access request entries by code."""

    def find(self, code: str) -> AdaptiveAccessRequestEntry | None: ...

    def save(self, item: AdaptiveAccessRequestEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAccessRequestEntry]: ...


@dataclass
class MemoryAdaptiveAccessRequestEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAccessRequestEntry]
    order: list[str]

    def find(self, code: str) -> AdaptiveAccessRequestEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAccessRequestEntry) -> None:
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

    def list(self) -> list[AdaptiveAccessRequestEntry]:
        out: list[AdaptiveAccessRequestEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_access_request_entry_store() -> AdaptiveAccessRequestEntryStore:
    return MemoryAdaptiveAccessRequestEntryStore(items={}, order=[])


@dataclass
class CachedAdaptiveAccessRequestEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAccessRequestEntryStore
    entries: dict[str, AdaptiveAccessRequestEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAccessRequestEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAccessRequestEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAccessRequestEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAccessRequestEntry]:
        return self.inner.list()


def new_cached_adaptive_access_request_entry_store(
    inner: MemoryAdaptiveAccessRequestEntryStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAccessRequestEntryStore:
    return CachedAdaptiveAccessRequestEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAccessRequestEntryQuery:
    """Selects adaptive access request entries. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAccessRequestEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAccessRequestEntry]) -> list[AdaptiveAccessRequestEntry]:
        matched: list[AdaptiveAccessRequestEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_access_request_entries(
    store: AdaptiveAccessRequestEntryStore,
    query: AdaptiveAccessRequestEntryQuery,
) -> list[AdaptiveAccessRequestEntry]:
    return query.apply(store.list())


def adaptive_access_request_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_access_request_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_adaptive_access_request_entry(score: float) -> str:
    """Names the band a adaptive access request entry score falls in."""
    if score < 7.1:
        return "medium"
    if score < 7.8:
        return "watch"
    if score < 13.3:
        return "elevated"
    if score < 96.8:
        return "critical"
    return "low"


def adaptive_access_request_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_lenient_audit_plans_for_entry(items: list[LenientAuditPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_adaptive_access_request_entries_from_plan(
    items: list[LenientAuditPlan],
) -> list[AdaptiveAccessRequestEntry]:
    out: list[AdaptiveAccessRequestEntry] = []
    for item in items:
        derived = new_adaptive_access_request_entry(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_adaptive_access_request_entry(item: AdaptiveAccessRequestEntry) -> str:
    return weighted_audit_forecast_bucket(item.measured_value())
