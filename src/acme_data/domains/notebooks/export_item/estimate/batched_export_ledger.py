"""Batched export ledgers: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BatchedExportLedgerStatus(StrEnum):
    """Where a batched export ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedExportLedger:
    """One batched export ledger, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    visible: bool
    label: str
    status: BatchedExportLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExportLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedExportLedgerStatus) -> bool:
        match self.status:
            case BatchedExportLedgerStatus.OPEN:
                match next_:
                    case BatchedExportLedgerStatus.REOPENED:
                        return True
                return False
            case BatchedExportLedgerStatus.IN_REVIEW:
                match next_:
                    case BatchedExportLedgerStatus.REOPENED | BatchedExportLedgerStatus.ARCHIVED:
                        return True
                return False
            case BatchedExportLedgerStatus.RESOLVED:
                match next_:
                    case BatchedExportLedgerStatus.REOPENED | BatchedExportLedgerStatus.ARCHIVED:
                        return True
                return False
            case BatchedExportLedgerStatus.REOPENED:
                return next_ == BatchedExportLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedExportLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched export ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> BatchedExportLedger:
        return BatchedExportLedger(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            visible=self.visible,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_export_ledger(code: str, title: str) -> BatchedExportLedger:
    """Starts a batched export ledger in status open."""
    return BatchedExportLedger(
        code=code,
        title=title,
        watermark=0,
        visible=False,
        label="",
        status=BatchedExportLedgerStatus.OPEN,
    )


class BatchedExportLedgerStore(Protocol):
    """Keeps batched export ledgers by code."""

    def find(self, code: str) -> BatchedExportLedger | None: ...

    def save(self, item: BatchedExportLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExportLedger]: ...


@dataclass
class MemoryBatchedExportLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExportLedger]
    order: list[str]

    def find(self, code: str) -> BatchedExportLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExportLedger) -> None:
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

    def list(self) -> list[BatchedExportLedger]:
        out: list[BatchedExportLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_export_ledger_store() -> BatchedExportLedgerStore:
    return MemoryBatchedExportLedgerStore(items={}, order=[])


@dataclass
class CachedBatchedExportLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExportLedgerStore
    entries: dict[str, BatchedExportLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExportLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExportLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExportLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExportLedger]:
        return self.inner.list()


def new_cached_batched_export_ledger_store(
    inner: MemoryBatchedExportLedgerStore,
    ttl: int,
    clock: Clock,
) -> BatchedExportLedgerStore:
    return CachedBatchedExportLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExportLedgerQuery:
    """Selects batched export ledgers. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExportLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExportLedger]) -> list[BatchedExportLedger]:
        matched: list[BatchedExportLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_export_ledgers(
    store: BatchedExportLedgerStore,
    query: BatchedExportLedgerQuery,
) -> list[BatchedExportLedger]:
    return query.apply(store.list())


def probe_batched_export_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-export-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_export_ledger(score: float) -> str:
    """Names the band a batched export ledger score falls in."""
    if score < 11.7:
        return "ok"
    if score < 41.5:
        return "high"
    return "minimal"


def batched_export_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
