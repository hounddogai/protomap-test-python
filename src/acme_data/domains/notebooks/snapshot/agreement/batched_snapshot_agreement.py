"""Batched snapshot agreements: the record, its stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.slot.adaptive_notebook_metric import AdaptiveNotebookMetric
from acme_data.domains.notebooks.notebook.slot.notebook_mapping import normalize_notebook_mapping_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedSnapshotAgreementStatus(StrEnum):
    """Where a batched snapshot agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BatchedSnapshotAgreement:
    """The record of a batched snapshot agreement and its current status."""

    code: str
    name: str
    tags: list[str]
    checksum: str
    quantity: int
    weight: float
    status: BatchedSnapshotAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSnapshotAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BatchedSnapshotAgreementStatus) -> bool:
        match self.status:
            case BatchedSnapshotAgreementStatus.OPEN:
                match next_:
                    case BatchedSnapshotAgreementStatus.RESOLVED | BatchedSnapshotAgreementStatus.REOPENED:
                        return True
                return False
            case BatchedSnapshotAgreementStatus.IN_REVIEW:
                return next_ == BatchedSnapshotAgreementStatus.REOPENED
            case BatchedSnapshotAgreementStatus.RESOLVED:
                return next_ == BatchedSnapshotAgreementStatus.REOPENED or next_ == BatchedSnapshotAgreementStatus.ARCHIVED
            case BatchedSnapshotAgreementStatus.REOPENED:
                return next_ == BatchedSnapshotAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: BatchedSnapshotAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched snapshot agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched snapshot agreement'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(float(self.quantity) + self.weight, 2)

    def copy(self) -> BatchedSnapshotAgreement:
        return BatchedSnapshotAgreement(
            code=self.code,
            name=self.name,
            tags=self.tags,
            checksum=self.checksum,
            quantity=self.quantity,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_snapshot_agreement(code: str, name: str) -> BatchedSnapshotAgreement:
    """Starts a batched snapshot agreement in status open."""
    return BatchedSnapshotAgreement(
        code=code,
        name=name,
        tags=[],
        checksum="",
        quantity=0,
        weight=0.0,
        status=BatchedSnapshotAgreementStatus.OPEN,
    )


class BatchedSnapshotAgreementStore(Protocol):
    """Keeps batched snapshot agreements by code."""

    def find(self, code: str) -> BatchedSnapshotAgreement | None: ...

    def save(self, item: BatchedSnapshotAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedSnapshotAgreement]: ...


@dataclass
class MemoryBatchedSnapshotAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedSnapshotAgreement]
    order: list[str]

    def find(self, code: str) -> BatchedSnapshotAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedSnapshotAgreement) -> None:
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

    def list(self) -> list[BatchedSnapshotAgreement]:
        out: list[BatchedSnapshotAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_snapshot_agreement_store() -> BatchedSnapshotAgreementStore:
    return MemoryBatchedSnapshotAgreementStore(items={}, order=[])


@dataclass
class CachedBatchedSnapshotAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedSnapshotAgreementStore
    entries: dict[str, BatchedSnapshotAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedSnapshotAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedSnapshotAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedSnapshotAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedSnapshotAgreement]:
        return self.inner.list()


def new_cached_batched_snapshot_agreement_store(
    inner: MemoryBatchedSnapshotAgreementStore,
    ttl: int,
    clock: Clock,
) -> BatchedSnapshotAgreementStore:
    return CachedBatchedSnapshotAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedSnapshotAgreementQuery:
    """Selects batched snapshot agreements. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedSnapshotAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedSnapshotAgreement]) -> list[BatchedSnapshotAgreement]:
        matched: list[BatchedSnapshotAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_snapshot_agreements(
    store: BatchedSnapshotAgreementStore,
    query: BatchedSnapshotAgreementQuery,
) -> list[BatchedSnapshotAgreement]:
    return query.apply(store.list())


@dataclass
class BatchedSnapshotAgreementReport:
    """Totals of batched snapshot agreements by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_batched_snapshot_agreement_report(
    title: str,
    items: list[BatchedSnapshotAgreement],
    clock: Clock,
) -> BatchedSnapshotAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedSnapshotAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_snapshot_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_snapshot_agreement(score: float) -> str:
    """Names the band a batched snapshot agreement score falls in."""
    if score < 41.6:
        return "ok"
    if score < 49.1:
        return "low"
    if score < 100.0:
        return "medium"
    return "elevated"


def summarize_adaptive_notebook_metrics_for_agreement(items: list[AdaptiveNotebookMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_snapshot_agreements_from_metric(
    items: list[AdaptiveNotebookMetric],
) -> list[BatchedSnapshotAgreement]:
    out: list[BatchedSnapshotAgreement] = []
    for item in items:
        derived = new_batched_snapshot_agreement(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_batched_snapshot_agreement(item: BatchedSnapshotAgreement) -> str:
    return normalize_notebook_mapping_code(item.code)
