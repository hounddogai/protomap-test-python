"""Domain batches: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DomainBatchStatus(StrEnum):
    """Where a domain batch is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DomainBatch:
    """One domain batch, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    row_count: int
    owner_team: str
    minimum: float
    reviewer: str
    description: str
    status: DomainBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainBatchStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DomainBatchStatus) -> bool:
        match self.status:
            case DomainBatchStatus.NEW:
                return next_ == DomainBatchStatus.FAILED
            case DomainBatchStatus.QUEUED:
                match next_:
                    case DomainBatchStatus.RUNNING | DomainBatchStatus.DONE:
                        return True
                return False
            case DomainBatchStatus.RUNNING:
                match next_:
                    case DomainBatchStatus.DONE | DomainBatchStatus.FAILED:
                        return True
                return False
            case DomainBatchStatus.DONE:
                return next_ == DomainBatchStatus.FAILED
        return False

    def move_to(self, next_: DomainBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(float(self.version) - self.minimum, 2)

    def copy(self) -> DomainBatch:
        return DomainBatch(
            code=self.code,
            name=self.name,
            version=self.version,
            row_count=self.row_count,
            owner_team=self.owner_team,
            minimum=self.minimum,
            reviewer=self.reviewer,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_domain_batch(code: str, name: str) -> DomainBatch:
    """Starts a domain batch in status new."""
    return DomainBatch(
        code=code,
        name=name,
        version=0,
        row_count=0,
        owner_team="",
        minimum=0.0,
        reviewer="",
        description="",
        status=DomainBatchStatus.NEW,
    )


class DomainBatchStore(Protocol):
    """Keeps domain batches by code."""

    def find(self, code: str) -> DomainBatch | None: ...

    def save(self, item: DomainBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainBatch]: ...


@dataclass
class MemoryDomainBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainBatch]
    order: list[str]

    def find(self, code: str) -> DomainBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainBatch) -> None:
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

    def list(self) -> list[DomainBatch]:
        out: list[DomainBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_batch_store() -> DomainBatchStore:
    return MemoryDomainBatchStore(items={}, order=[])


@dataclass
class CachedDomainBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainBatchStore
    entries: dict[str, DomainBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainBatch]:
        return self.inner.list()


def new_cached_domain_batch_store(inner: MemoryDomainBatchStore, ttl: int, clock: Clock) -> DomainBatchStore:
    return CachedDomainBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainBatchQuery:
    """Selects domain batches. Empty fields match all."""

    owner_team: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainBatch) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainBatch]) -> list[DomainBatch]:
        matched: list[DomainBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_batches(store: DomainBatchStore, query: DomainBatchQuery) -> list[DomainBatch]:
    return query.apply(store.list())


def domain_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_domain_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def domain_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
