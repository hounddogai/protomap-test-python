"""Adaptive analysis thresholds: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveAnalysisThresholdStatus(StrEnum):
    """Where a adaptive analysis threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveAnalysisThreshold:
    """One adaptive analysis threshold, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    updated_at: int
    source: str
    notes: str
    ratio: float
    schema_version: int
    name: str
    status: AdaptiveAnalysisThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAnalysisThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAnalysisThresholdStatus) -> bool:
        match self.status:
            case AdaptiveAnalysisThresholdStatus.OPEN:
                return next_ == AdaptiveAnalysisThresholdStatus.REOPENED
            case AdaptiveAnalysisThresholdStatus.IN_REVIEW:
                return next_ == AdaptiveAnalysisThresholdStatus.ARCHIVED
            case AdaptiveAnalysisThresholdStatus.RESOLVED:
                match next_:
                    case AdaptiveAnalysisThresholdStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveAnalysisThresholdStatus.REOPENED:
                return next_ == AdaptiveAnalysisThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: AdaptiveAnalysisThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive analysis threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(self.budget - float(self.updated_at), 2)

    def copy(self) -> AdaptiveAnalysisThreshold:
        return AdaptiveAnalysisThreshold(
            code=self.code,
            title=self.title,
            budget=self.budget,
            updated_at=self.updated_at,
            source=self.source,
            notes=self.notes,
            ratio=self.ratio,
            schema_version=self.schema_version,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_analysis_threshold(code: str, title: str) -> AdaptiveAnalysisThreshold:
    """Starts a adaptive analysis threshold in status open."""
    return AdaptiveAnalysisThreshold(
        code=code,
        title=title,
        budget=0.0,
        updated_at=0,
        source="",
        notes="",
        ratio=0.0,
        schema_version=0,
        name="",
        status=AdaptiveAnalysisThresholdStatus.OPEN,
    )


class AdaptiveAnalysisThresholdStore(Protocol):
    """Keeps adaptive analysis thresholds by code."""

    def find(self, code: str) -> AdaptiveAnalysisThreshold | None: ...

    def save(self, item: AdaptiveAnalysisThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAnalysisThreshold]: ...


@dataclass
class MemoryAdaptiveAnalysisThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAnalysisThreshold]
    order: list[str]

    def find(self, code: str) -> AdaptiveAnalysisThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAnalysisThreshold) -> None:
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

    def list(self) -> list[AdaptiveAnalysisThreshold]:
        out: list[AdaptiveAnalysisThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_analysis_threshold_store() -> AdaptiveAnalysisThresholdStore:
    return MemoryAdaptiveAnalysisThresholdStore(items={}, order=[])


@dataclass
class CachedAdaptiveAnalysisThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAnalysisThresholdStore
    entries: dict[str, AdaptiveAnalysisThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAnalysisThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAnalysisThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAnalysisThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAnalysisThreshold]:
        return self.inner.list()


def new_cached_adaptive_analysis_threshold_store(
    inner: MemoryAdaptiveAnalysisThresholdStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAnalysisThresholdStore:
    return CachedAdaptiveAnalysisThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAnalysisThresholdQuery:
    """Selects adaptive analysis thresholds. Empty fields match all."""

    source: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAnalysisThreshold) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAnalysisThreshold]) -> list[AdaptiveAnalysisThreshold]:
        matched: list[AdaptiveAnalysisThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_analysis_thresholds(
    store: AdaptiveAnalysisThresholdStore,
    query: AdaptiveAnalysisThresholdQuery,
) -> list[AdaptiveAnalysisThreshold]:
    return query.apply(store.list())


@dataclass
class AdaptiveAnalysisThresholdReport:
    """Totals of adaptive analysis thresholds by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_adaptive_analysis_threshold_report(
    title: str,
    items: list[AdaptiveAnalysisThreshold],
    clock: Clock,
) -> AdaptiveAnalysisThresholdReport:
    groups: dict[str, list[AdaptiveAnalysisThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveAnalysisThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return AdaptiveAnalysisThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_analysis_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_analysis_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
