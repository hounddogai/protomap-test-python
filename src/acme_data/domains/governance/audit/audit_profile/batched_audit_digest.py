"""Batched audit digests: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedAuditDigestStatus(StrEnum):
    """Where a batched audit digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedAuditDigest:
    """A batched audit digest. Its code is unique within a tenant."""

    code: str
    title: str
    grace_days: int
    weight: float
    currency: str
    ratio: float
    cost: float
    status: BatchedAuditDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditDigestStatus) -> bool:
        match self.status:
            case BatchedAuditDigestStatus.PLANNED:
                return next_ == BatchedAuditDigestStatus.IN_PROGRESS
            case BatchedAuditDigestStatus.SCHEDULED:
                return next_ == BatchedAuditDigestStatus.IN_PROGRESS or next_ == BatchedAuditDigestStatus.CANCELLED
            case BatchedAuditDigestStatus.IN_PROGRESS:
                match next_:
                    case BatchedAuditDigestStatus.CANCELLED:
                        return True
                return False
            case BatchedAuditDigestStatus.COMPLETED:
                return next_ == BatchedAuditDigestStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedAuditDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_load(self) -> float:
        return round(float(self.grace_days) + self.cost, 2)

    def copy(self) -> BatchedAuditDigest:
        return BatchedAuditDigest(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            weight=self.weight,
            currency=self.currency,
            ratio=self.ratio,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_batched_audit_digest(code: str, title: str) -> BatchedAuditDigest:
    """Starts a batched audit digest in status planned."""
    return BatchedAuditDigest(
        code=code,
        title=title,
        grace_days=0,
        weight=0.0,
        currency="",
        ratio=0.0,
        cost=0.0,
        status=BatchedAuditDigestStatus.PLANNED,
    )


class BatchedAuditDigestStore(Protocol):
    """Keeps batched audit digests by code."""

    def find(self, code: str) -> BatchedAuditDigest | None: ...

    def save(self, item: BatchedAuditDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedAuditDigest]: ...


@dataclass
class MemoryBatchedAuditDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedAuditDigest]
    order: list[str]

    def find(self, code: str) -> BatchedAuditDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedAuditDigest) -> None:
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

    def list(self) -> list[BatchedAuditDigest]:
        out: list[BatchedAuditDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_audit_digest_store() -> BatchedAuditDigestStore:
    return MemoryBatchedAuditDigestStore(items={}, order=[])


@dataclass
class CachedBatchedAuditDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedAuditDigestStore
    entries: dict[str, BatchedAuditDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedAuditDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedAuditDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedAuditDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedAuditDigest]:
        return self.inner.list()


def new_cached_batched_audit_digest_store(
    inner: MemoryBatchedAuditDigestStore,
    ttl: int,
    clock: Clock,
) -> BatchedAuditDigestStore:
    return CachedBatchedAuditDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedAuditDigestQuery:
    """Selects batched audit digests. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedAuditDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedAuditDigest]) -> list[BatchedAuditDigest]:
        matched: list[BatchedAuditDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_audit_digests(
    store: BatchedAuditDigestStore,
    query: BatchedAuditDigestQuery,
) -> list[BatchedAuditDigest]:
    return query.apply(store.list())


@dataclass
class BatchedAuditDigestReport:
    """Totals of batched audit digests by title."""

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


def build_batched_audit_digest_report(
    title: str,
    items: list[BatchedAuditDigest],
    clock: Clock,
) -> BatchedAuditDigestReport:
    groups: dict[str, list[BatchedAuditDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedAuditDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return BatchedAuditDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_batched_audit_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_audit_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13414.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13414.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_batched_audit_digest_code(code: str) -> str:
    """Puts a batched audit digest code in its canonical BAD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BAD-"):
        return clean
    return f"BAD-{clean.replace(' ', '-')}"
