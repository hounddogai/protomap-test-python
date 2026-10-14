"""Rolling measure tiers: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_tier.adaptive_cache_entry_proposal import (
    normalize_adaptive_cache_entry_proposal_code,
)
from acme_data.domains.semantic.cache_entry.entry_tier.primary_cache_entry_tier import PrimaryCacheEntryTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingMeasureTierStatus(StrEnum):
    """Where a rolling measure tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingMeasureTier:
    """The record of a rolling measure tier and its current status."""

    code: str
    title: str
    revision: int
    threshold: float
    label: str
    budget: float
    status: RollingMeasureTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMeasureTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingMeasureTierStatus) -> bool:
        match self.status:
            case RollingMeasureTierStatus.PLANNED:
                return next_ == RollingMeasureTierStatus.SCHEDULED or next_ == RollingMeasureTierStatus.IN_PROGRESS
            case RollingMeasureTierStatus.SCHEDULED:
                return next_ == RollingMeasureTierStatus.IN_PROGRESS
            case RollingMeasureTierStatus.IN_PROGRESS:
                match next_:
                    case RollingMeasureTierStatus.COMPLETED:
                        return True
                return False
            case RollingMeasureTierStatus.COMPLETED:
                return next_ == RollingMeasureTierStatus.CANCELLED
        return False

    def move_to(self, next_: RollingMeasureTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling measure tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'rolling measure tier'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.budget + float(self.revision), 2)

    def copy(self) -> RollingMeasureTier:
        return RollingMeasureTier(
            code=self.code,
            title=self.title,
            revision=self.revision,
            threshold=self.threshold,
            label=self.label,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_measure_tier(code: str, title: str) -> RollingMeasureTier:
    """Starts a rolling measure tier in status planned."""
    return RollingMeasureTier(
        code=code,
        title=title,
        revision=0,
        threshold=0.0,
        label="",
        budget=0.0,
        status=RollingMeasureTierStatus.PLANNED,
    )


class RollingMeasureTierStore(Protocol):
    """Keeps rolling measure tiers by code."""

    def find(self, code: str) -> RollingMeasureTier | None: ...

    def save(self, item: RollingMeasureTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMeasureTier]: ...


@dataclass
class MemoryRollingMeasureTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMeasureTier]
    order: list[str]

    def find(self, code: str) -> RollingMeasureTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMeasureTier) -> None:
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

    def list(self) -> list[RollingMeasureTier]:
        out: list[RollingMeasureTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_measure_tier_store() -> RollingMeasureTierStore:
    return MemoryRollingMeasureTierStore(items={}, order=[])


@dataclass
class CachedRollingMeasureTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMeasureTierStore
    entries: dict[str, RollingMeasureTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMeasureTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMeasureTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMeasureTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMeasureTier]:
        return self.inner.list()


def new_cached_rolling_measure_tier_store(
    inner: MemoryRollingMeasureTierStore,
    ttl: int,
    clock: Clock,
) -> RollingMeasureTierStore:
    return CachedRollingMeasureTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMeasureTierQuery:
    """Selects rolling measure tiers. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMeasureTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMeasureTier]) -> list[RollingMeasureTier]:
        matched: list[RollingMeasureTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_measure_tiers(
    store: RollingMeasureTierStore,
    query: RollingMeasureTierQuery,
) -> list[RollingMeasureTier]:
    return query.apply(store.list())


@dataclass
class RollingMeasureTierView:
    """How screens and exports show a rolling measure tier."""

    code: str
    title: str
    revision: str
    threshold: str
    label: str
    budget_text: str
    status_label: str


def to_rolling_measure_tier_view(item: RollingMeasureTier) -> RollingMeasureTierView:
    return RollingMeasureTierView(
        code=item.code,
        title=truncate(item.title, 120),
        revision=str(item.revision),
        threshold=format(item.threshold, ".2f"),
        label=item.label,
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_measure_tier_views(items: list[RollingMeasureTier]) -> list[RollingMeasureTierView]:
    views: list[RollingMeasureTierView] = []
    for item in items:
        views.append(to_rolling_measure_tier_view(item))
    return views


def sum_rolling_measure_tier_view(view: RollingMeasureTierView) -> float:
    parsed_revision = int(view.revision)
    parsed_threshold = float(view.threshold)
    parsed_budget = float(view.budget_text)
    return float(parsed_revision) + parsed_threshold + parsed_budget


@dataclass
class RollingMeasureTierReport:
    """Totals of rolling measure tiers by title."""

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


def build_rolling_measure_tier_report(
    title: str,
    items: list[RollingMeasureTier],
    clock: Clock,
) -> RollingMeasureTierReport:
    groups: dict[str, list[RollingMeasureTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingMeasureTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return RollingMeasureTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_measure_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_measure_tier_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_rolling_measure_tier(score: float) -> str:
    """Names the band a rolling measure tier score falls in."""
    if score < 46.3:
        return "elevated"
    if score < 77.4:
        return "critical"
    if score < 77.4:
        return "medium"
    if score < 94.9:
        return "high"
    return "minimal"


def summarize_primary_cache_entry_tiers_for_tier(items: list[PrimaryCacheEntryTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rolling_measure_tiers_from_tier(items: list[PrimaryCacheEntryTier]) -> list[RollingMeasureTier]:
    out: list[RollingMeasureTier] = []
    for item in items:
        derived = new_rolling_measure_tier(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_rolling_measure_tier(item: RollingMeasureTier) -> str:
    return normalize_adaptive_cache_entry_proposal_code(item.code)
