"""Adaptive join path allocations: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.segment.tiered_measure_slot import (
    TieredMeasureSlot,
    classify_tiered_measure_slot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveJoinPathAllocationStatus(StrEnum):
    """Where a adaptive join path allocation is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveJoinPathAllocation:
    """One adaptive join path allocation, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    limit: int
    phone: str
    channel: str
    external_ref: str
    dataset_id: str
    status: AdaptiveJoinPathAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveJoinPathAllocationStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveJoinPathAllocationStatus) -> bool:
        match self.status:
            case AdaptiveJoinPathAllocationStatus.PLANNED:
                match next_:
                    case AdaptiveJoinPathAllocationStatus.CANCELLED:
                        return True
                return False
            case AdaptiveJoinPathAllocationStatus.SCHEDULED:
                match next_:
                    case AdaptiveJoinPathAllocationStatus.COMPLETED | AdaptiveJoinPathAllocationStatus.CANCELLED:
                        return True
                return False
            case AdaptiveJoinPathAllocationStatus.IN_PROGRESS:
                return next_ == AdaptiveJoinPathAllocationStatus.COMPLETED or next_ == AdaptiveJoinPathAllocationStatus.CANCELLED
            case AdaptiveJoinPathAllocationStatus.COMPLETED:
                return next_ == AdaptiveJoinPathAllocationStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveJoinPathAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive join path allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(self.score + float(self.limit), 2)

    def copy(self) -> AdaptiveJoinPathAllocation:
        return AdaptiveJoinPathAllocation(
            code=self.code,
            title=self.title,
            score=self.score,
            limit=self.limit,
            phone=self.phone,
            channel=self.channel,
            external_ref=self.external_ref,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_join_path_allocation(code: str, title: str) -> AdaptiveJoinPathAllocation:
    """Starts a adaptive join path allocation in status planned."""
    return AdaptiveJoinPathAllocation(
        code=code,
        title=title,
        score=0.0,
        limit=0,
        phone="",
        channel="",
        external_ref="",
        dataset_id="",
        status=AdaptiveJoinPathAllocationStatus.PLANNED,
    )


class AdaptiveJoinPathAllocationStore(Protocol):
    """Keeps adaptive join path allocations by code."""

    def find(self, code: str) -> AdaptiveJoinPathAllocation | None: ...

    def save(self, item: AdaptiveJoinPathAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveJoinPathAllocation]: ...


@dataclass
class MemoryAdaptiveJoinPathAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveJoinPathAllocation]
    order: list[str]

    def find(self, code: str) -> AdaptiveJoinPathAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveJoinPathAllocation) -> None:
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

    def list(self) -> list[AdaptiveJoinPathAllocation]:
        out: list[AdaptiveJoinPathAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_join_path_allocation_store() -> AdaptiveJoinPathAllocationStore:
    return MemoryAdaptiveJoinPathAllocationStore(items={}, order=[])


@dataclass
class CachedAdaptiveJoinPathAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveJoinPathAllocationStore
    entries: dict[str, AdaptiveJoinPathAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveJoinPathAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveJoinPathAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveJoinPathAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveJoinPathAllocation]:
        return self.inner.list()


def new_cached_adaptive_join_path_allocation_store(
    inner: MemoryAdaptiveJoinPathAllocationStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveJoinPathAllocationStore:
    return CachedAdaptiveJoinPathAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveJoinPathAllocationQuery:
    """Selects adaptive join path allocations. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveJoinPathAllocation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveJoinPathAllocation]) -> list[AdaptiveJoinPathAllocation]:
        matched: list[AdaptiveJoinPathAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_join_path_allocations(
    store: AdaptiveJoinPathAllocationStore,
    query: AdaptiveJoinPathAllocationQuery,
) -> list[AdaptiveJoinPathAllocation]:
    return query.apply(store.list())


@dataclass
class AdaptiveJoinPathAllocationView:
    """How screens and exports show a adaptive join path allocation."""

    code_text: str
    title: str
    score_text: str
    limit: str
    phone: str
    channel: str
    external_ref: str
    dataset_id_text: str
    status_label: str


def to_adaptive_join_path_allocation_view(item: AdaptiveJoinPathAllocation) -> AdaptiveJoinPathAllocationView:
    return AdaptiveJoinPathAllocationView(
        code_text=item.code,
        title=item.title,
        score_text=format(item.score, ".2f"),
        limit=str(item.limit),
        phone=item.phone,
        channel=item.channel,
        external_ref=truncate(item.external_ref, 40),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_join_path_allocation_views(
    items: list[AdaptiveJoinPathAllocation],
) -> list[AdaptiveJoinPathAllocationView]:
    views: list[AdaptiveJoinPathAllocationView] = []
    for item in items:
        views.append(to_adaptive_join_path_allocation_view(item))
    return views


def sum_adaptive_join_path_allocation_view(view: AdaptiveJoinPathAllocationView) -> float:
    parsed_score = float(view.score_text)
    parsed_limit = int(view.limit)
    return parsed_score + float(parsed_limit)


@dataclass
class AdaptiveJoinPathAllocationReport:
    """Totals of adaptive join path allocations by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_adaptive_join_path_allocation_report(
    title: str,
    items: list[AdaptiveJoinPathAllocation],
    clock: Clock,
) -> AdaptiveJoinPathAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveJoinPathAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_adaptive_join_path_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-join-path-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_join_path_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_adaptive_join_path_allocation(score: float) -> str:
    """Names the band a adaptive join path allocation score falls in."""
    if score < 34.5:
        return "watch"
    if score < 49.1:
        return "low"
    return "critical"


def summarize_tiered_measure_slots_for_allocation(items: list[TieredMeasureSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_join_path_allocations_from_slot(
    items: list[TieredMeasureSlot],
) -> list[AdaptiveJoinPathAllocation]:
    out: list[AdaptiveJoinPathAllocation] = []
    for item in items:
        derived = new_adaptive_join_path_allocation(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_adaptive_join_path_allocation(item: AdaptiveJoinPathAllocation) -> str:
    return classify_tiered_measure_slot(item.weighted_exposure())
