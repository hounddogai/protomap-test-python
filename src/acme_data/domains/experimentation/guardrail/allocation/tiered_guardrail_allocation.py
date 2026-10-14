"""Tiered guardrail allocations: the record, its stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.tiered_analysis_notice.primary_analysis_notice import (
    PrimaryAnalysisNotice,
)
from acme_data.domains.experimentation.analysis.tiered_analysis_notice.regional_analysis_plan import (
    regional_analysis_plan_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredGuardrailAllocationStatus(StrEnum):
    """Where a tiered guardrail allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredGuardrailAllocation:
    """A tiered guardrail allocation as the guardrail team keeps it."""

    code: str
    title: str
    sample_rate: float
    dataset_id: str
    phone: str
    maximum: float
    category: str
    created_at: int
    owner_team: str
    status: TieredGuardrailAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailAllocationStatus) -> bool:
        match self.status:
            case TieredGuardrailAllocationStatus.OPEN:
                return next_ == TieredGuardrailAllocationStatus.IN_REVIEW or next_ == TieredGuardrailAllocationStatus.REOPENED
            case TieredGuardrailAllocationStatus.IN_REVIEW:
                match next_:
                    case TieredGuardrailAllocationStatus.RESOLVED:
                        return True
                return False
            case TieredGuardrailAllocationStatus.RESOLVED:
                match next_:
                    case TieredGuardrailAllocationStatus.REOPENED:
                        return True
                return False
            case TieredGuardrailAllocationStatus.REOPENED:
                return next_ == TieredGuardrailAllocationStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredGuardrailAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_value(self) -> float:
        return round(self.sample_rate - self.maximum, 2)

    def copy(self) -> TieredGuardrailAllocation:
        return TieredGuardrailAllocation(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            phone=self.phone,
            maximum=self.maximum,
            category=self.category,
            created_at=self.created_at,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_guardrail_allocation(code: str, title: str) -> TieredGuardrailAllocation:
    """Starts a tiered guardrail allocation in status open."""
    return TieredGuardrailAllocation(
        code=code,
        title=title,
        sample_rate=0.0,
        dataset_id="",
        phone="",
        maximum=0.0,
        category="",
        created_at=0,
        owner_team="",
        status=TieredGuardrailAllocationStatus.OPEN,
    )


class TieredGuardrailAllocationStore(Protocol):
    """Keeps tiered guardrail allocations by code."""

    def find(self, code: str) -> TieredGuardrailAllocation | None: ...

    def save(self, item: TieredGuardrailAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGuardrailAllocation]: ...


@dataclass
class MemoryTieredGuardrailAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGuardrailAllocation]
    order: list[str]

    def find(self, code: str) -> TieredGuardrailAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGuardrailAllocation) -> None:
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

    def list(self) -> list[TieredGuardrailAllocation]:
        out: list[TieredGuardrailAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_guardrail_allocation_store() -> TieredGuardrailAllocationStore:
    return MemoryTieredGuardrailAllocationStore(items={}, order=[])


@dataclass
class CachedTieredGuardrailAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGuardrailAllocationStore
    entries: dict[str, TieredGuardrailAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGuardrailAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGuardrailAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGuardrailAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGuardrailAllocation]:
        return self.inner.list()


def new_cached_tiered_guardrail_allocation_store(
    inner: MemoryTieredGuardrailAllocationStore,
    ttl: int,
    clock: Clock,
) -> TieredGuardrailAllocationStore:
    return CachedTieredGuardrailAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGuardrailAllocationQuery:
    """Selects tiered guardrail allocations. Empty fields match all."""

    category: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGuardrailAllocation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGuardrailAllocation]) -> list[TieredGuardrailAllocation]:
        matched: list[TieredGuardrailAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_guardrail_allocations(
    store: TieredGuardrailAllocationStore,
    query: TieredGuardrailAllocationQuery,
) -> list[TieredGuardrailAllocation]:
    return query.apply(store.list())


@dataclass
class TieredGuardrailAllocationReport:
    """Totals of tiered guardrail allocations by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_tiered_guardrail_allocation_report(
    title: str,
    items: list[TieredGuardrailAllocation],
    clock: Clock,
) -> TieredGuardrailAllocationReport:
    groups: dict[str, list[TieredGuardrailAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredGuardrailAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return TieredGuardrailAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_guardrail_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_tiered_guardrail_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-guardrail-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_guardrail_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41881.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41881.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_guardrail_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_primary_analysis_notices_for_allocation(items: list[PrimaryAnalysisNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_tiered_guardrail_allocations_from_notice(
    items: list[PrimaryAnalysisNotice],
) -> list[TieredGuardrailAllocation]:
    out: list[TieredGuardrailAllocation] = []
    for item in items:
        derived = new_tiered_guardrail_allocation(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_tiered_guardrail_allocation(item: TieredGuardrailAllocation) -> str:
    return regional_analysis_plan_bucket(item.projected_value())
