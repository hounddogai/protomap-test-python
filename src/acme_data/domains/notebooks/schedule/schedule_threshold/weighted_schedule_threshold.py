"""Weighted schedule thresholds: the record, its stores, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.draft.strict_snapshot_assignment import (
    StrictSnapshotAssignment,
    classify_strict_snapshot_assignment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedScheduleThresholdStatus(StrEnum):
    """Where a weighted schedule threshold is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedScheduleThreshold:
    """A weighted schedule threshold as the schedule team keeps it."""

    code: str
    label: str
    accuracy: float
    owner_id: str
    minimum: float
    name: str
    description: str
    ratio: float
    status: WeightedScheduleThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedScheduleThresholdStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedScheduleThresholdStatus) -> bool:
        match self.status:
            case WeightedScheduleThresholdStatus.REQUESTED:
                return next_ == WeightedScheduleThresholdStatus.GRANTED or next_ == WeightedScheduleThresholdStatus.REVOKED
            case WeightedScheduleThresholdStatus.GRANTED:
                match next_:
                    case WeightedScheduleThresholdStatus.REVOKED | WeightedScheduleThresholdStatus.EXPIRED:
                        return True
                return False
            case WeightedScheduleThresholdStatus.REVOKED:
                return next_ == WeightedScheduleThresholdStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedScheduleThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted schedule threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted schedule threshold'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.minimum - self.accuracy, 2)

    def copy(self) -> WeightedScheduleThreshold:
        return WeightedScheduleThreshold(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            minimum=self.minimum,
            name=self.name,
            description=self.description,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_schedule_threshold(code: str, label: str) -> WeightedScheduleThreshold:
    """Starts a weighted schedule threshold in status requested."""
    return WeightedScheduleThreshold(
        code=code,
        label=label,
        accuracy=0.0,
        owner_id="",
        minimum=0.0,
        name="",
        description="",
        ratio=0.0,
        status=WeightedScheduleThresholdStatus.REQUESTED,
    )


class WeightedScheduleThresholdStore(Protocol):
    """Keeps weighted schedule thresholds by code."""

    def find(self, code: str) -> WeightedScheduleThreshold | None: ...

    def save(self, item: WeightedScheduleThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedScheduleThreshold]: ...


@dataclass
class MemoryWeightedScheduleThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedScheduleThreshold]
    order: list[str]

    def find(self, code: str) -> WeightedScheduleThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedScheduleThreshold) -> None:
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

    def list(self) -> list[WeightedScheduleThreshold]:
        out: list[WeightedScheduleThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_schedule_threshold_store() -> WeightedScheduleThresholdStore:
    return MemoryWeightedScheduleThresholdStore(items={}, order=[])


@dataclass
class CachedWeightedScheduleThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedScheduleThresholdStore
    entries: dict[str, WeightedScheduleThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedScheduleThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedScheduleThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedScheduleThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedScheduleThreshold]:
        return self.inner.list()


def new_cached_weighted_schedule_threshold_store(
    inner: MemoryWeightedScheduleThresholdStore,
    ttl: int,
    clock: Clock,
) -> WeightedScheduleThresholdStore:
    return CachedWeightedScheduleThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedScheduleThresholdQuery:
    """Selects weighted schedule thresholds. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedScheduleThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedScheduleThreshold]) -> list[WeightedScheduleThreshold]:
        matched: list[WeightedScheduleThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_schedule_thresholds(
    store: WeightedScheduleThresholdStore,
    query: WeightedScheduleThresholdQuery,
) -> list[WeightedScheduleThreshold]:
    return query.apply(store.list())


@dataclass
class WeightedScheduleThresholdReport:
    """Totals of weighted schedule thresholds by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_schedule_threshold_report(
    title: str,
    items: list[WeightedScheduleThreshold],
    clock: Clock,
) -> WeightedScheduleThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedScheduleThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_schedule_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20923.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20923.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_schedule_threshold(score: float) -> str:
    """Names the band a weighted schedule threshold score falls in."""
    if score < 20.0:
        return "medium"
    if score < 26.8:
        return "ok"
    if score < 51.0:
        return "watch"
    if score < 98.0:
        return "minimal"
    return "critical"


def weighted_schedule_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def weighted_schedule_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_strict_snapshot_assignments_for_threshold(items: list[StrictSnapshotAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_schedule_thresholds_from_assignment(
    items: list[StrictSnapshotAssignment],
) -> list[WeightedScheduleThreshold]:
    out: list[WeightedScheduleThreshold] = []
    for item in items:
        derived = new_weighted_schedule_threshold(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_weighted_schedule_threshold(item: WeightedScheduleThreshold) -> str:
    return classify_strict_snapshot_assignment(item.adjusted_total())
