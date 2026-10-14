"""Batched notebook bundles: the record, its stores, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class BatchedNotebookBundleStatus(StrEnum):
    """Where a batched notebook bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedNotebookBundle:
    """The record of a batched notebook bundle and its current status."""

    code: str
    label: str
    starts_at: int
    source: str
    attributes: dict[str, str]
    bytes_scanned: int
    schema_version: int
    segment: str
    status: BatchedNotebookBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedNotebookBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedNotebookBundleStatus) -> bool:
        match self.status:
            case BatchedNotebookBundleStatus.IDLE:
                return next_ == BatchedNotebookBundleStatus.READY
            case BatchedNotebookBundleStatus.WARMING:
                match next_:
                    case BatchedNotebookBundleStatus.STOPPED:
                        return True
                return False
            case BatchedNotebookBundleStatus.READY:
                match next_:
                    case BatchedNotebookBundleStatus.DRAINING | BatchedNotebookBundleStatus.STOPPED:
                        return True
                return False
            case BatchedNotebookBundleStatus.DRAINING:
                return next_ == BatchedNotebookBundleStatus.STOPPED
        return False

    def move_to(self, next_: BatchedNotebookBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched notebook bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.schema_version) - float(self.bytes_scanned), 2)

    def copy(self) -> BatchedNotebookBundle:
        return BatchedNotebookBundle(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            source=self.source,
            attributes=self.attributes,
            bytes_scanned=self.bytes_scanned,
            schema_version=self.schema_version,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_notebook_bundle(code: str, label: str) -> BatchedNotebookBundle:
    """Starts a batched notebook bundle in status idle."""
    return BatchedNotebookBundle(
        code=code,
        label=label,
        starts_at=0,
        source="",
        attributes={},
        bytes_scanned=0,
        schema_version=0,
        segment="",
        status=BatchedNotebookBundleStatus.IDLE,
    )


class BatchedNotebookBundleStore(Protocol):
    """Keeps batched notebook bundles by code."""

    def find(self, code: str) -> BatchedNotebookBundle | None: ...

    def save(self, item: BatchedNotebookBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedNotebookBundle]: ...


@dataclass
class MemoryBatchedNotebookBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedNotebookBundle]
    order: list[str]

    def find(self, code: str) -> BatchedNotebookBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedNotebookBundle) -> None:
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

    def list(self) -> list[BatchedNotebookBundle]:
        out: list[BatchedNotebookBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_notebook_bundle_store() -> BatchedNotebookBundleStore:
    return MemoryBatchedNotebookBundleStore(items={}, order=[])


@dataclass
class CachedBatchedNotebookBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedNotebookBundleStore
    entries: dict[str, BatchedNotebookBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedNotebookBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedNotebookBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedNotebookBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedNotebookBundle]:
        return self.inner.list()


def new_cached_batched_notebook_bundle_store(
    inner: MemoryBatchedNotebookBundleStore,
    ttl: int,
    clock: Clock,
) -> BatchedNotebookBundleStore:
    return CachedBatchedNotebookBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedNotebookBundleQuery:
    """Selects batched notebook bundles. Empty fields match all."""

    source: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedNotebookBundle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedNotebookBundle]) -> list[BatchedNotebookBundle]:
        matched: list[BatchedNotebookBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_notebook_bundles(
    store: BatchedNotebookBundleStore,
    query: BatchedNotebookBundleQuery,
) -> list[BatchedNotebookBundle]:
    return query.apply(store.list())


def normalize_batched_notebook_bundle_code(code: str) -> str:
    """Puts a batched notebook bundle code in its canonical BNB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BNB-"):
        return clean
    return f"BNB-{clean.replace(' ', '-')}"


def batched_notebook_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_notebook_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46542.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46542.0:
            break
        spent += amount
        accepted += 1
    return accepted
