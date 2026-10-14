"""Strict domain mappings: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class StrictDomainMappingStatus(StrEnum):
    """Where a strict domain mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictDomainMapping:
    """One strict domain mapping, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    freshness_hours: int
    approved: bool
    window_days: int
    checksum: str
    expires_at: int
    duration_minutes: int
    phone: str
    status: StrictDomainMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDomainMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictDomainMappingStatus) -> bool:
        match self.status:
            case StrictDomainMappingStatus.DRAFT:
                match next_:
                    case StrictDomainMappingStatus.ACTIVE | StrictDomainMappingStatus.SUSPENDED:
                        return True
                return False
            case StrictDomainMappingStatus.PENDING:
                return next_ == StrictDomainMappingStatus.ACTIVE or next_ == StrictDomainMappingStatus.CLOSED
            case StrictDomainMappingStatus.ACTIVE:
                match next_:
                    case StrictDomainMappingStatus.SUSPENDED | StrictDomainMappingStatus.CLOSED:
                        return True
                return False
            case StrictDomainMappingStatus.SUSPENDED:
                return next_ == StrictDomainMappingStatus.CLOSED
        return False

    def move_to(self, next_: StrictDomainMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict domain mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'strict domain mapping'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.row_count) * float(self.window_days), 2)

    def copy(self) -> StrictDomainMapping:
        return StrictDomainMapping(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            window_days=self.window_days,
            checksum=self.checksum,
            expires_at=self.expires_at,
            duration_minutes=self.duration_minutes,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_domain_mapping(code: str, name: str) -> StrictDomainMapping:
    """Starts a strict domain mapping in status draft."""
    return StrictDomainMapping(
        code=code,
        name=name,
        row_count=0,
        freshness_hours=0,
        approved=False,
        window_days=0,
        checksum="",
        expires_at=0,
        duration_minutes=0,
        phone="",
        status=StrictDomainMappingStatus.DRAFT,
    )


class StrictDomainMappingStore(Protocol):
    """Keeps strict domain mappings by code."""

    def find(self, code: str) -> StrictDomainMapping | None: ...

    def save(self, item: StrictDomainMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDomainMapping]: ...


@dataclass
class MemoryStrictDomainMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDomainMapping]
    order: list[str]

    def find(self, code: str) -> StrictDomainMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDomainMapping) -> None:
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

    def list(self) -> list[StrictDomainMapping]:
        out: list[StrictDomainMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_domain_mapping_store() -> StrictDomainMappingStore:
    return MemoryStrictDomainMappingStore(items={}, order=[])


@dataclass
class CachedStrictDomainMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDomainMappingStore
    entries: dict[str, StrictDomainMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDomainMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDomainMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDomainMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDomainMapping]:
        return self.inner.list()


def new_cached_strict_domain_mapping_store(
    inner: MemoryStrictDomainMappingStore,
    ttl: int,
    clock: Clock,
) -> StrictDomainMappingStore:
    return CachedStrictDomainMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDomainMappingQuery:
    """Selects strict domain mappings. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDomainMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDomainMapping]) -> list[StrictDomainMapping]:
        matched: list[StrictDomainMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_domain_mappings(
    store: StrictDomainMappingStore,
    query: StrictDomainMappingQuery,
) -> list[StrictDomainMapping]:
    return query.apply(store.list())


def normalize_strict_domain_mapping_code(code: str) -> str:
    """Puts a strict domain mapping code in its canonical SDM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDM-"):
        return clean
    return f"SDM-{clean.replace(' ', '-')}"


def classify_strict_domain_mapping(score: float) -> str:
    """Names the band a strict domain mapping score falls in."""
    if score < 2.4:
        return "ok"
    if score < 23.2:
        return "watch"
    if score < 33.0:
        return "elevated"
    if score < 53.4:
        return "low"
    return "medium"
