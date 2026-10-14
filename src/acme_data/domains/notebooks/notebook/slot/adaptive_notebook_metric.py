"""Adaptive notebook metrics: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.entry.default_snapshot_review import default_snapshot_review_bucket
from acme_data.domains.notebooks.snapshot.entry.snapshot_entry import SnapshotEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveNotebookMetricStatus(StrEnum):
    """Where a adaptive notebook metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveNotebookMetric:
    """A adaptive notebook metric. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    segment: str
    country: str
    unit: str
    duration_minutes: int
    status: AdaptiveNotebookMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveNotebookMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveNotebookMetricStatus) -> bool:
        match self.status:
            case AdaptiveNotebookMetricStatus.IDLE:
                match next_:
                    case AdaptiveNotebookMetricStatus.DRAINING:
                        return True
                return False
            case AdaptiveNotebookMetricStatus.WARMING:
                match next_:
                    case AdaptiveNotebookMetricStatus.READY | AdaptiveNotebookMetricStatus.DRAINING:
                        return True
                return False
            case AdaptiveNotebookMetricStatus.READY:
                match next_:
                    case AdaptiveNotebookMetricStatus.DRAINING | AdaptiveNotebookMetricStatus.STOPPED:
                        return True
                return False
            case AdaptiveNotebookMetricStatus.DRAINING:
                match next_:
                    case AdaptiveNotebookMetricStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveNotebookMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive notebook metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> AdaptiveNotebookMetric:
        return AdaptiveNotebookMetric(
            code=self.code,
            title=self.title,
            currency=self.currency,
            segment=self.segment,
            country=self.country,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_notebook_metric(code: str, title: str) -> AdaptiveNotebookMetric:
    """Starts a adaptive notebook metric in status idle."""
    return AdaptiveNotebookMetric(
        code=code,
        title=title,
        currency="",
        segment="",
        country="",
        unit="",
        duration_minutes=0,
        status=AdaptiveNotebookMetricStatus.IDLE,
    )


class AdaptiveNotebookMetricStore(Protocol):
    """Keeps adaptive notebook metrics by code."""

    def find(self, code: str) -> AdaptiveNotebookMetric | None: ...

    def save(self, item: AdaptiveNotebookMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveNotebookMetric]: ...


@dataclass
class MemoryAdaptiveNotebookMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveNotebookMetric]
    order: list[str]

    def find(self, code: str) -> AdaptiveNotebookMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveNotebookMetric) -> None:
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

    def list(self) -> list[AdaptiveNotebookMetric]:
        out: list[AdaptiveNotebookMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_notebook_metric_store() -> AdaptiveNotebookMetricStore:
    return MemoryAdaptiveNotebookMetricStore(items={}, order=[])


@dataclass
class CachedAdaptiveNotebookMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveNotebookMetricStore
    entries: dict[str, AdaptiveNotebookMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveNotebookMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveNotebookMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveNotebookMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveNotebookMetric]:
        return self.inner.list()


def new_cached_adaptive_notebook_metric_store(
    inner: MemoryAdaptiveNotebookMetricStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveNotebookMetricStore:
    return CachedAdaptiveNotebookMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveNotebookMetricQuery:
    """Selects adaptive notebook metrics. Empty fields match all."""

    segment: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveNotebookMetric) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveNotebookMetric]) -> list[AdaptiveNotebookMetric]:
        matched: list[AdaptiveNotebookMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_notebook_metrics(
    store: AdaptiveNotebookMetricStore,
    query: AdaptiveNotebookMetricQuery,
) -> list[AdaptiveNotebookMetric]:
    return query.apply(store.list())


@dataclass
class AdaptiveNotebookMetricView:
    """How screens and exports show a adaptive notebook metric."""

    code_text: str
    title: str
    currency_text: str
    segment: str
    country_text: str
    unit: str
    duration_minutes: str
    status_label: str


def to_adaptive_notebook_metric_view(item: AdaptiveNotebookMetric) -> AdaptiveNotebookMetricView:
    return AdaptiveNotebookMetricView(
        code_text=item.code,
        title=item.title,
        currency_text=item.currency,
        segment=truncate(item.segment, 40),
        country_text=item.country,
        unit=truncate(item.unit, 40),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_notebook_metric_views(items: list[AdaptiveNotebookMetric]) -> list[AdaptiveNotebookMetricView]:
    views: list[AdaptiveNotebookMetricView] = []
    for item in items:
        views.append(to_adaptive_notebook_metric_view(item))
    return views


def sum_adaptive_notebook_metric_view(view: AdaptiveNotebookMetricView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_duration_minutes)


@dataclass
class AdaptiveNotebookMetricReport:
    """Totals of adaptive notebook metrics by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_adaptive_notebook_metric_report(
    title: str,
    items: list[AdaptiveNotebookMetric],
    clock: Clock,
) -> AdaptiveNotebookMetricReport:
    groups: dict[str, list[AdaptiveNotebookMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveNotebookMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveNotebookMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_adaptive_notebook_metric_code(code: str) -> str:
    """Puts a adaptive notebook metric code in its canonical ANM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ANM-"):
        return clean
    return f"ANM-{clean.replace(' ', '-')}"


def merge_adaptive_notebook_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_snapshot_entries_for_metric(items: list[SnapshotEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_adaptive_notebook_metrics_from_entry(items: list[SnapshotEntry]) -> list[AdaptiveNotebookMetric]:
    out: list[AdaptiveNotebookMetric] = []
    for item in items:
        derived = new_adaptive_notebook_metric(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_adaptive_notebook_metric(item: AdaptiveNotebookMetric) -> str:
    return default_snapshot_review_bucket(item.measured_value())
