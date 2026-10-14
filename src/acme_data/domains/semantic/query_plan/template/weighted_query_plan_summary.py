"""Weighted query plan summaries: the record, its stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.preference.cache_entry_preference import CacheEntryPreference
from acme_data.domains.semantic.cache_entry.preference.capped_cache_entry_template import (
    capped_cache_entry_template_weight,
)
from acme_data.domains.semantic.view.entry.manual_view_cycle import ManualViewCycle
from acme_data.domains.semantic.view.entry.view_entry import view_entry_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedQueryPlanSummaryStatus(StrEnum):
    """Where a weighted query plan summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedQueryPlanSummary:
    """A weighted query plan summary as the query plan team keeps it."""

    code: str
    name: str
    sample_rate: float
    updated_at: int
    capacity: int
    status: WeightedQueryPlanSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQueryPlanSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedQueryPlanSummaryStatus) -> bool:
        match self.status:
            case WeightedQueryPlanSummaryStatus.DRAFT:
                match next_:
                    case WeightedQueryPlanSummaryStatus.PENDING | WeightedQueryPlanSummaryStatus.ACTIVE:
                        return True
                return False
            case WeightedQueryPlanSummaryStatus.PENDING:
                match next_:
                    case WeightedQueryPlanSummaryStatus.ACTIVE:
                        return True
                return False
            case WeightedQueryPlanSummaryStatus.ACTIVE:
                match next_:
                    case WeightedQueryPlanSummaryStatus.SUSPENDED | WeightedQueryPlanSummaryStatus.CLOSED:
                        return True
                return False
            case WeightedQueryPlanSummaryStatus.SUSPENDED:
                match next_:
                    case WeightedQueryPlanSummaryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedQueryPlanSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted query plan summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted query plan summary'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.updated_at) + self.sample_rate, 2)

    def copy(self) -> WeightedQueryPlanSummary:
        return WeightedQueryPlanSummary(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            updated_at=self.updated_at,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_query_plan_summary(code: str, name: str) -> WeightedQueryPlanSummary:
    """Starts a weighted query plan summary in status draft."""
    return WeightedQueryPlanSummary(
        code=code,
        name=name,
        sample_rate=0.0,
        updated_at=0,
        capacity=0,
        status=WeightedQueryPlanSummaryStatus.DRAFT,
    )


class WeightedQueryPlanSummaryStore(Protocol):
    """Keeps weighted query plan summaries by code."""

    def find(self, code: str) -> WeightedQueryPlanSummary | None: ...

    def save(self, item: WeightedQueryPlanSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQueryPlanSummary]: ...


@dataclass
class MemoryWeightedQueryPlanSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQueryPlanSummary]
    order: list[str]

    def find(self, code: str) -> WeightedQueryPlanSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQueryPlanSummary) -> None:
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

    def list(self) -> list[WeightedQueryPlanSummary]:
        out: list[WeightedQueryPlanSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_query_plan_summary_store() -> WeightedQueryPlanSummaryStore:
    return MemoryWeightedQueryPlanSummaryStore(items={}, order=[])


@dataclass
class CachedWeightedQueryPlanSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQueryPlanSummaryStore
    entries: dict[str, WeightedQueryPlanSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQueryPlanSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQueryPlanSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQueryPlanSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQueryPlanSummary]:
        return self.inner.list()


def new_cached_weighted_query_plan_summary_store(
    inner: MemoryWeightedQueryPlanSummaryStore,
    ttl: int,
    clock: Clock,
) -> WeightedQueryPlanSummaryStore:
    return CachedWeightedQueryPlanSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQueryPlanSummaryQuery:
    """Selects weighted query plan summaries. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQueryPlanSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQueryPlanSummary]) -> list[WeightedQueryPlanSummary]:
        matched: list[WeightedQueryPlanSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_query_plan_summaries(
    store: WeightedQueryPlanSummaryStore,
    query: WeightedQueryPlanSummaryQuery,
) -> list[WeightedQueryPlanSummary]:
    return query.apply(store.list())


def weighted_query_plan_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_weighted_query_plan_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-query-plan-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_query_plan_summary_code(code: str) -> str:
    """Puts a weighted query plan summary code in its canonical WQPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WQPS-"):
        return clean
    return f"WQPS-{clean.replace(' ', '-')}"


def summarize_cache_entry_preferences_for_summary(items: list[CacheEntryPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_weighted_query_plan_summaries_from_preference(
    items: list[CacheEntryPreference],
) -> list[WeightedQueryPlanSummary]:
    out: list[WeightedQueryPlanSummary] = []
    for item in items:
        derived = new_weighted_query_plan_summary(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_weighted_query_plan_summary(item: WeightedQueryPlanSummary) -> float:
    return capped_cache_entry_template_weight(5, True)


def summarize_manual_view_cycles_for_summary(items: list[ManualViewCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_weighted_query_plan_summaries_from_cycle(items: list[ManualViewCycle]) -> list[WeightedQueryPlanSummary]:
    out: list[WeightedQueryPlanSummary] = []
    for item in items:
        derived = new_weighted_query_plan_summary(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_weighted_query_plan_summary(item: WeightedQueryPlanSummary) -> float:
    return view_entry_weight(3, True)
