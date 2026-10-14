"""Batched training run entries: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedTrainingRunEntryStatus(StrEnum):
    """Where a batched training run entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedTrainingRunEntry:
    """A batched training run entry. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    region: str
    amount: float
    attributes: dict[str, str]
    status: BatchedTrainingRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedTrainingRunEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedTrainingRunEntryStatus) -> bool:
        match self.status:
            case BatchedTrainingRunEntryStatus.IDLE:
                match next_:
                    case BatchedTrainingRunEntryStatus.WARMING | BatchedTrainingRunEntryStatus.DRAINING:
                        return True
                return False
            case BatchedTrainingRunEntryStatus.WARMING:
                match next_:
                    case BatchedTrainingRunEntryStatus.STOPPED:
                        return True
                return False
            case BatchedTrainingRunEntryStatus.READY:
                match next_:
                    case BatchedTrainingRunEntryStatus.DRAINING | BatchedTrainingRunEntryStatus.STOPPED:
                        return True
                return False
            case BatchedTrainingRunEntryStatus.DRAINING:
                match next_:
                    case BatchedTrainingRunEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedTrainingRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched training run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched training run entry'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.bytes_scanned) + self.amount, 2)

    def copy(self) -> BatchedTrainingRunEntry:
        return BatchedTrainingRunEntry(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            region=self.region,
            amount=self.amount,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_batched_training_run_entry(code: str, title: str) -> BatchedTrainingRunEntry:
    """Starts a batched training run entry in status idle."""
    return BatchedTrainingRunEntry(
        code=code,
        title=title,
        bytes_scanned=0,
        region="",
        amount=0.0,
        attributes={},
        status=BatchedTrainingRunEntryStatus.IDLE,
    )


class BatchedTrainingRunEntryStore(Protocol):
    """Keeps batched training run entries by code."""

    def find(self, code: str) -> BatchedTrainingRunEntry | None: ...

    def save(self, item: BatchedTrainingRunEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedTrainingRunEntry]: ...


@dataclass
class MemoryBatchedTrainingRunEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedTrainingRunEntry]
    order: list[str]

    def find(self, code: str) -> BatchedTrainingRunEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedTrainingRunEntry) -> None:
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

    def list(self) -> list[BatchedTrainingRunEntry]:
        out: list[BatchedTrainingRunEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_training_run_entry_store() -> BatchedTrainingRunEntryStore:
    return MemoryBatchedTrainingRunEntryStore(items={}, order=[])


@dataclass
class CachedBatchedTrainingRunEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedTrainingRunEntryStore
    entries: dict[str, BatchedTrainingRunEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedTrainingRunEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedTrainingRunEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedTrainingRunEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedTrainingRunEntry]:
        return self.inner.list()


def new_cached_batched_training_run_entry_store(
    inner: MemoryBatchedTrainingRunEntryStore,
    ttl: int,
    clock: Clock,
) -> BatchedTrainingRunEntryStore:
    return CachedBatchedTrainingRunEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedTrainingRunEntryQuery:
    """Selects batched training run entries. Empty fields match all."""

    region: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedTrainingRunEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedTrainingRunEntry]) -> list[BatchedTrainingRunEntry]:
        matched: list[BatchedTrainingRunEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_training_run_entries(
    store: BatchedTrainingRunEntryStore,
    query: BatchedTrainingRunEntryQuery,
) -> list[BatchedTrainingRunEntry]:
    return query.apply(store.list())


def probe_batched_training_run_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-training-run-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_training_run_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def batched_training_run_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_training_run_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16597.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16597.0:
            break
        spent += amount
        accepted += 1
    return accepted
