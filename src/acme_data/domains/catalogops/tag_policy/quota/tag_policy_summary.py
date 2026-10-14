"""Tag policy summaries: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.group.certification_cycle import CertificationCycle
from acme_data.domains.catalogops.certification.group.certification_group import certification_group_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TagPolicySummaryStatus(StrEnum):
    """Where a tag policy summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TagPolicySummary:
    """One tag policy summary, with what the planners need to act on it."""

    code: str
    name: str
    row_count: int
    active: bool
    partition: str
    watermark: int
    drift: float
    label: str
    batch_size: int
    locale: str
    status: TagPolicySummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicySummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicySummaryStatus) -> bool:
        match self.status:
            case TagPolicySummaryStatus.REQUESTED:
                return next_ == TagPolicySummaryStatus.REVOKED
            case TagPolicySummaryStatus.GRANTED:
                match next_:
                    case TagPolicySummaryStatus.REVOKED | TagPolicySummaryStatus.EXPIRED:
                        return True
                return False
            case TagPolicySummaryStatus.REVOKED:
                return next_ == TagPolicySummaryStatus.EXPIRED
        return False

    def move_to(self, next_: TagPolicySummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(self.drift + float(self.row_count), 2)

    def copy(self) -> TagPolicySummary:
        return TagPolicySummary(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            active=self.active,
            partition=self.partition,
            watermark=self.watermark,
            drift=self.drift,
            label=self.label,
            batch_size=self.batch_size,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tag_policy_summary(code: str, name: str) -> TagPolicySummary:
    """Starts a tag policy summary in status requested."""
    return TagPolicySummary(
        code=code,
        name=name,
        row_count=0,
        active=False,
        partition="",
        watermark=0,
        drift=0.0,
        label="",
        batch_size=0,
        locale="",
        status=TagPolicySummaryStatus.REQUESTED,
    )


class TagPolicySummaryStore(Protocol):
    """Keeps tag policy summaries by code."""

    def find(self, code: str) -> TagPolicySummary | None: ...

    def save(self, item: TagPolicySummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicySummary]: ...


@dataclass
class MemoryTagPolicySummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicySummary]
    order: list[str]

    def find(self, code: str) -> TagPolicySummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicySummary) -> None:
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

    def list(self) -> list[TagPolicySummary]:
        out: list[TagPolicySummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_summary_store() -> TagPolicySummaryStore:
    return MemoryTagPolicySummaryStore(items={}, order=[])


@dataclass
class CachedTagPolicySummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicySummaryStore
    entries: dict[str, TagPolicySummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicySummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicySummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicySummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicySummary]:
        return self.inner.list()


def new_cached_tag_policy_summary_store(
    inner: MemoryTagPolicySummaryStore,
    ttl: int,
    clock: Clock,
) -> TagPolicySummaryStore:
    return CachedTagPolicySummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicySummaryQuery:
    """Selects tag policy summaries. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicySummary) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicySummary]) -> list[TagPolicySummary]:
        matched: list[TagPolicySummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_summaries(store: TagPolicySummaryStore, query: TagPolicySummaryQuery) -> list[TagPolicySummary]:
    return query.apply(store.list())


@dataclass
class TagPolicySummaryView:
    """How screens and exports show a tag policy summary."""

    code: str
    name_text: str
    row_count: str
    active: str
    partition: str
    watermark: str
    drift: str
    label: str
    batch_size: str
    locale: str
    status_label: str


def to_tag_policy_summary_view(item: TagPolicySummary) -> TagPolicySummaryView:
    return TagPolicySummaryView(
        code=item.code,
        name_text=item.name,
        row_count=str(item.row_count),
        active=f"{item.active}",
        partition=item.partition,
        watermark=str(item.watermark),
        drift=format(item.drift, ".2f"),
        label=item.label,
        batch_size=str(item.batch_size),
        locale=truncate(item.locale, 80),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_summary_views(items: list[TagPolicySummary]) -> list[TagPolicySummaryView]:
    views: list[TagPolicySummaryView] = []
    for item in items:
        views.append(to_tag_policy_summary_view(item))
    return views


def sum_tag_policy_summary_view(view: TagPolicySummaryView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_watermark = int(view.watermark)
    parsed_drift = float(view.drift)
    return float(parsed_row_count) + float(parsed_watermark) + parsed_drift


def merge_tag_policy_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tag_policy_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16801.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16801.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tag_policy_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_certification_cycles_for_summary(items: list[CertificationCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_tag_policy_summaries_from_cycle(items: list[CertificationCycle]) -> list[TagPolicySummary]:
    out: list[TagPolicySummary] = []
    for item in items:
        derived = new_tag_policy_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_tag_policy_summary(item: TagPolicySummary) -> float:
    return certification_group_weight(9, True)
