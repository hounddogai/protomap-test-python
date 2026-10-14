"""Manual experiment summaries: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualExperimentSummaryStatus(StrEnum):
    """Where a manual experiment summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualExperimentSummary:
    """A manual experiment summary. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    grace_days: int
    capacity: int
    timezone: str
    watermark: int
    category: str
    pinned: bool
    sequence: int
    status: ManualExperimentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExperimentSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualExperimentSummaryStatus) -> bool:
        match self.status:
            case ManualExperimentSummaryStatus.CREATED:
                return next_ == ManualExperimentSummaryStatus.VALIDATED
            case ManualExperimentSummaryStatus.VALIDATED:
                return next_ == ManualExperimentSummaryStatus.PUBLISHED or next_ == ManualExperimentSummaryStatus.RETIRED
            case ManualExperimentSummaryStatus.PUBLISHED:
                match next_:
                    case ManualExperimentSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualExperimentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual experiment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual experiment summary'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.capacity) - float(self.watermark), 2)

    def copy(self) -> ManualExperimentSummary:
        return ManualExperimentSummary(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            grace_days=self.grace_days,
            capacity=self.capacity,
            timezone=self.timezone,
            watermark=self.watermark,
            category=self.category,
            pinned=self.pinned,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_experiment_summary(code: str, title: str) -> ManualExperimentSummary:
    """Starts a manual experiment summary in status created."""
    return ManualExperimentSummary(
        code=code,
        title=title,
        accuracy=0.0,
        grace_days=0,
        capacity=0,
        timezone="",
        watermark=0,
        category="",
        pinned=False,
        sequence=0,
        status=ManualExperimentSummaryStatus.CREATED,
    )


class ManualExperimentSummaryStore(Protocol):
    """Keeps manual experiment summaries by code."""

    def find(self, code: str) -> ManualExperimentSummary | None: ...

    def save(self, item: ManualExperimentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExperimentSummary]: ...


@dataclass
class MemoryManualExperimentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExperimentSummary]
    order: list[str]

    def find(self, code: str) -> ManualExperimentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExperimentSummary) -> None:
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

    def list(self) -> list[ManualExperimentSummary]:
        out: list[ManualExperimentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_experiment_summary_store() -> ManualExperimentSummaryStore:
    return MemoryManualExperimentSummaryStore(items={}, order=[])


@dataclass
class CachedManualExperimentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExperimentSummaryStore
    entries: dict[str, ManualExperimentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExperimentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExperimentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExperimentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExperimentSummary]:
        return self.inner.list()


def new_cached_manual_experiment_summary_store(
    inner: MemoryManualExperimentSummaryStore,
    ttl: int,
    clock: Clock,
) -> ManualExperimentSummaryStore:
    return CachedManualExperimentSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExperimentSummaryQuery:
    """Selects manual experiment summaries. Empty fields match all."""

    category: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExperimentSummary) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExperimentSummary]) -> list[ManualExperimentSummary]:
        matched: list[ManualExperimentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_experiment_summaries(
    store: ManualExperimentSummaryStore,
    query: ManualExperimentSummaryQuery,
) -> list[ManualExperimentSummary]:
    return query.apply(store.list())


@dataclass
class ManualExperimentSummaryReport:
    """Totals of manual experiment summaries by category."""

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


def build_manual_experiment_summary_report(
    title: str,
    items: list[ManualExperimentSummary],
    clock: Clock,
) -> ManualExperimentSummaryReport:
    groups: dict[str, list[ManualExperimentSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualExperimentSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return ManualExperimentSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_manual_experiment_summary(score: float) -> str:
    """Names the band a manual experiment summary score falls in."""
    if score < 7.9:
        return "medium"
    if score < 22.0:
        return "elevated"
    if score < 26.0:
        return "critical"
    if score < 74.7:
        return "minimal"
    return "watch"


def manual_experiment_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
