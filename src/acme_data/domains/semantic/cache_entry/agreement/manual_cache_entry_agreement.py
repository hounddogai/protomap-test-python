"""Manual cache entry agreements: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class ManualCacheEntryAgreementStatus(StrEnum):
    """Where a manual cache entry agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualCacheEntryAgreement:
    """A manual cache entry agreement. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    notes: str
    currency: str
    capacity: int
    row_count: int
    revision: int
    segment: str
    status: ManualCacheEntryAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCacheEntryAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualCacheEntryAgreementStatus) -> bool:
        match self.status:
            case ManualCacheEntryAgreementStatus.OPEN:
                return next_ == ManualCacheEntryAgreementStatus.RESOLVED or next_ == ManualCacheEntryAgreementStatus.ARCHIVED
            case ManualCacheEntryAgreementStatus.IN_REVIEW:
                match next_:
                    case ManualCacheEntryAgreementStatus.RESOLVED | ManualCacheEntryAgreementStatus.ARCHIVED:
                        return True
                return False
            case ManualCacheEntryAgreementStatus.RESOLVED:
                match next_:
                    case ManualCacheEntryAgreementStatus.REOPENED:
                        return True
                return False
            case ManualCacheEntryAgreementStatus.REOPENED:
                match next_:
                    case ManualCacheEntryAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualCacheEntryAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cache entry agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.capacity) + float(self.row_count), 2)

    def copy(self) -> ManualCacheEntryAgreement:
        return ManualCacheEntryAgreement(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            currency=self.currency,
            capacity=self.capacity,
            row_count=self.row_count,
            revision=self.revision,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_cache_entry_agreement(code: str, label: str) -> ManualCacheEntryAgreement:
    """Starts a manual cache entry agreement in status open."""
    return ManualCacheEntryAgreement(
        code=code,
        label=label,
        freshness_hours=0,
        notes="",
        currency="",
        capacity=0,
        row_count=0,
        revision=0,
        segment="",
        status=ManualCacheEntryAgreementStatus.OPEN,
    )


class ManualCacheEntryAgreementStore(Protocol):
    """Keeps manual cache entry agreements by code."""

    def find(self, code: str) -> ManualCacheEntryAgreement | None: ...

    def save(self, item: ManualCacheEntryAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCacheEntryAgreement]: ...


@dataclass
class MemoryManualCacheEntryAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCacheEntryAgreement]
    order: list[str]

    def find(self, code: str) -> ManualCacheEntryAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCacheEntryAgreement) -> None:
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

    def list(self) -> list[ManualCacheEntryAgreement]:
        out: list[ManualCacheEntryAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cache_entry_agreement_store() -> ManualCacheEntryAgreementStore:
    return MemoryManualCacheEntryAgreementStore(items={}, order=[])


@dataclass
class CachedManualCacheEntryAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCacheEntryAgreementStore
    entries: dict[str, ManualCacheEntryAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCacheEntryAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCacheEntryAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCacheEntryAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCacheEntryAgreement]:
        return self.inner.list()


def new_cached_manual_cache_entry_agreement_store(
    inner: MemoryManualCacheEntryAgreementStore,
    ttl: int,
    clock: Clock,
) -> ManualCacheEntryAgreementStore:
    return CachedManualCacheEntryAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCacheEntryAgreementQuery:
    """Selects manual cache entry agreements. Empty fields match all."""

    segment: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCacheEntryAgreement) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCacheEntryAgreement]) -> list[ManualCacheEntryAgreement]:
        matched: list[ManualCacheEntryAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cache_entry_agreements(
    store: ManualCacheEntryAgreementStore,
    query: ManualCacheEntryAgreementQuery,
) -> list[ManualCacheEntryAgreement]:
    return query.apply(store.list())


def manual_cache_entry_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20812.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20812.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_cache_entry_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
