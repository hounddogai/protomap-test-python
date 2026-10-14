"""Capped access request summaries: the record, its stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.assignment.batched_retention_group import BatchedRetentionGroup
from acme_data.domains.governance.retention.assignment.tiered_retention_ledger import tiered_retention_ledger_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedAccessRequestSummaryStatus(StrEnum):
    """Where a capped access request summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedAccessRequestSummary:
    """A capped access request summary as the access request team keeps it."""

    code: str
    title: str
    feature_name: str
    contact_email: str
    row_count: int
    notes: str
    floor_value: float
    status: CappedAccessRequestSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAccessRequestSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedAccessRequestSummaryStatus) -> bool:
        match self.status:
            case CappedAccessRequestSummaryStatus.PROPOSED:
                return next_ == CappedAccessRequestSummaryStatus.REJECTED
            case CappedAccessRequestSummaryStatus.APPROVED:
                return next_ == CappedAccessRequestSummaryStatus.REJECTED or next_ == CappedAccessRequestSummaryStatus.WITHDRAWN
            case CappedAccessRequestSummaryStatus.REJECTED:
                return next_ == CappedAccessRequestSummaryStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedAccessRequestSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped access request summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(self.floor_value - float(self.row_count), 2)

    def copy(self) -> CappedAccessRequestSummary:
        return CappedAccessRequestSummary(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            contact_email=self.contact_email,
            row_count=self.row_count,
            notes=self.notes,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_access_request_summary(code: str, title: str) -> CappedAccessRequestSummary:
    """Starts a capped access request summary in status proposed."""
    return CappedAccessRequestSummary(
        code=code,
        title=title,
        feature_name="",
        contact_email="",
        row_count=0,
        notes="",
        floor_value=0.0,
        status=CappedAccessRequestSummaryStatus.PROPOSED,
    )


class CappedAccessRequestSummaryStore(Protocol):
    """Keeps capped access request summaries by code."""

    def find(self, code: str) -> CappedAccessRequestSummary | None: ...

    def save(self, item: CappedAccessRequestSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAccessRequestSummary]: ...


@dataclass
class MemoryCappedAccessRequestSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAccessRequestSummary]
    order: list[str]

    def find(self, code: str) -> CappedAccessRequestSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAccessRequestSummary) -> None:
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

    def list(self) -> list[CappedAccessRequestSummary]:
        out: list[CappedAccessRequestSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_access_request_summary_store() -> CappedAccessRequestSummaryStore:
    return MemoryCappedAccessRequestSummaryStore(items={}, order=[])


@dataclass
class CachedCappedAccessRequestSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAccessRequestSummaryStore
    entries: dict[str, CappedAccessRequestSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAccessRequestSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAccessRequestSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAccessRequestSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAccessRequestSummary]:
        return self.inner.list()


def new_cached_capped_access_request_summary_store(
    inner: MemoryCappedAccessRequestSummaryStore,
    ttl: int,
    clock: Clock,
) -> CappedAccessRequestSummaryStore:
    return CachedCappedAccessRequestSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAccessRequestSummaryQuery:
    """Selects capped access request summaries. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAccessRequestSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAccessRequestSummary]) -> list[CappedAccessRequestSummary]:
        matched: list[CappedAccessRequestSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_access_request_summaries(
    store: CappedAccessRequestSummaryStore,
    query: CappedAccessRequestSummaryQuery,
) -> list[CappedAccessRequestSummary]:
    return query.apply(store.list())


@dataclass
class CappedAccessRequestSummaryView:
    """How screens and exports show a capped access request summary."""

    code_text: str
    title: str
    feature_name: str
    contact_email: str
    row_count_text: str
    notes: str
    floor_value: str
    status_label: str


def to_capped_access_request_summary_view(item: CappedAccessRequestSummary) -> CappedAccessRequestSummaryView:
    return CappedAccessRequestSummaryView(
        code_text=item.code,
        title=item.title,
        feature_name=item.feature_name,
        contact_email=item.contact_email,
        row_count_text=str(item.row_count),
        notes=truncate(item.notes, 64),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_access_request_summary_views(
    items: list[CappedAccessRequestSummary],
) -> list[CappedAccessRequestSummaryView]:
    views: list[CappedAccessRequestSummaryView] = []
    for item in items:
        views.append(to_capped_access_request_summary_view(item))
    return views


def sum_capped_access_request_summary_view(view: CappedAccessRequestSummaryView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_row_count) + parsed_floor_value


def capped_access_request_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def capped_access_request_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_batched_retention_groups_for_summary(items: list[BatchedRetentionGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_capped_access_request_summaries_from_group(
    items: list[BatchedRetentionGroup],
) -> list[CappedAccessRequestSummary]:
    out: list[CappedAccessRequestSummary] = []
    for item in items:
        derived = new_capped_access_request_summary(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_capped_access_request_summary(item: CappedAccessRequestSummary) -> str:
    return tiered_retention_ledger_bucket(item.weighted_total())
