"""Warehouse credit batches: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditBatchStatus(StrEnum):
    """Where a warehouse credit batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WarehouseCreditBatch:
    """A warehouse credit batch as the warehouse credit team keeps it."""

    code: str
    title: str
    amount: float
    null_ratio: float
    column: str
    status: WarehouseCreditBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditBatchStatus) -> bool:
        match self.status:
            case WarehouseCreditBatchStatus.IDLE:
                return next_ == WarehouseCreditBatchStatus.STOPPED
            case WarehouseCreditBatchStatus.WARMING:
                match next_:
                    case WarehouseCreditBatchStatus.STOPPED:
                        return True
                return False
            case WarehouseCreditBatchStatus.READY:
                match next_:
                    case WarehouseCreditBatchStatus.STOPPED:
                        return True
                return False
            case WarehouseCreditBatchStatus.DRAINING:
                return next_ == WarehouseCreditBatchStatus.STOPPED
        return False

    def move_to(self, next_: WarehouseCreditBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_volume(self) -> float:
        return round(self.amount * self.null_ratio, 2)

    def copy(self) -> WarehouseCreditBatch:
        return WarehouseCreditBatch(
            code=self.code,
            title=self.title,
            amount=self.amount,
            null_ratio=self.null_ratio,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_warehouse_credit_batch(code: str, title: str) -> WarehouseCreditBatch:
    """Starts a warehouse credit batch in status idle."""
    return WarehouseCreditBatch(
        code=code,
        title=title,
        amount=0.0,
        null_ratio=0.0,
        column="",
        status=WarehouseCreditBatchStatus.IDLE,
    )


class WarehouseCreditBatchStore(Protocol):
    """Keeps warehouse credit batches by code."""

    def find(self, code: str) -> WarehouseCreditBatch | None: ...

    def save(self, item: WarehouseCreditBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditBatch]: ...


@dataclass
class MemoryWarehouseCreditBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditBatch]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditBatch) -> None:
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

    def list(self) -> list[WarehouseCreditBatch]:
        out: list[WarehouseCreditBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_batch_store() -> WarehouseCreditBatchStore:
    return MemoryWarehouseCreditBatchStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditBatchStore
    entries: dict[str, WarehouseCreditBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditBatch]:
        return self.inner.list()


def new_cached_warehouse_credit_batch_store(
    inner: MemoryWarehouseCreditBatchStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditBatchStore:
    return CachedWarehouseCreditBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditBatchQuery:
    """Selects warehouse credit batches. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditBatch]) -> list[WarehouseCreditBatch]:
        matched: list[WarehouseCreditBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_batches(
    store: WarehouseCreditBatchStore,
    query: WarehouseCreditBatchQuery,
) -> list[WarehouseCreditBatch]:
    return query.apply(store.list())


@dataclass
class WarehouseCreditBatchReport:
    """Totals of warehouse credit batches by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_warehouse_credit_batch_report(
    title: str,
    items: list[WarehouseCreditBatch],
    clock: Clock,
) -> WarehouseCreditBatchReport:
    groups: dict[str, list[WarehouseCreditBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WarehouseCreditBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return WarehouseCreditBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def warehouse_credit_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_warehouse_credit_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_warehouse_credit_batch_code(code: str) -> str:
    """Puts a warehouse credit batch code in its canonical WCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCB-"):
        return clean
    return f"WCB-{clean.replace(' ', '-')}"
