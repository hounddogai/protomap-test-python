"""Adaptive schedule manifests: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.run_override.adaptive_cell_run_override import (
    adaptive_cell_run_override_bucket,
)
from acme_data.domains.notebooks.cell_run.run_override.legacy_cell_run_cycle import LegacyCellRunCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveScheduleManifestStatus(StrEnum):
    """Where a adaptive schedule manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveScheduleManifest:
    """One adaptive schedule manifest, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    limit: int
    source: str
    status: AdaptiveScheduleManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveScheduleManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveScheduleManifestStatus) -> bool:
        match self.status:
            case AdaptiveScheduleManifestStatus.REQUESTED:
                match next_:
                    case AdaptiveScheduleManifestStatus.GRANTED | AdaptiveScheduleManifestStatus.REVOKED:
                        return True
                return False
            case AdaptiveScheduleManifestStatus.GRANTED:
                return next_ == AdaptiveScheduleManifestStatus.EXPIRED
            case AdaptiveScheduleManifestStatus.REVOKED:
                return next_ == AdaptiveScheduleManifestStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveScheduleManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive schedule manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive schedule manifest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> AdaptiveScheduleManifest:
        return AdaptiveScheduleManifest(
            code=self.code,
            label=self.label,
            tags=self.tags,
            limit=self.limit,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_schedule_manifest(code: str, label: str) -> AdaptiveScheduleManifest:
    """Starts a adaptive schedule manifest in status requested."""
    return AdaptiveScheduleManifest(
        code=code,
        label=label,
        tags=[],
        limit=0,
        source="",
        status=AdaptiveScheduleManifestStatus.REQUESTED,
    )


class AdaptiveScheduleManifestStore(Protocol):
    """Keeps adaptive schedule manifests by code."""

    def find(self, code: str) -> AdaptiveScheduleManifest | None: ...

    def save(self, item: AdaptiveScheduleManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveScheduleManifest]: ...


@dataclass
class MemoryAdaptiveScheduleManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveScheduleManifest]
    order: list[str]

    def find(self, code: str) -> AdaptiveScheduleManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveScheduleManifest) -> None:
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

    def list(self) -> list[AdaptiveScheduleManifest]:
        out: list[AdaptiveScheduleManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_schedule_manifest_store() -> AdaptiveScheduleManifestStore:
    return MemoryAdaptiveScheduleManifestStore(items={}, order=[])


@dataclass
class CachedAdaptiveScheduleManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveScheduleManifestStore
    entries: dict[str, AdaptiveScheduleManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveScheduleManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveScheduleManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveScheduleManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveScheduleManifest]:
        return self.inner.list()


def new_cached_adaptive_schedule_manifest_store(
    inner: MemoryAdaptiveScheduleManifestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveScheduleManifestStore:
    return CachedAdaptiveScheduleManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveScheduleManifestQuery:
    """Selects adaptive schedule manifests. Empty fields match all."""

    source: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveScheduleManifest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveScheduleManifest]) -> list[AdaptiveScheduleManifest]:
        matched: list[AdaptiveScheduleManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_schedule_manifests(
    store: AdaptiveScheduleManifestStore,
    query: AdaptiveScheduleManifestQuery,
) -> list[AdaptiveScheduleManifest]:
    return query.apply(store.list())


@dataclass
class AdaptiveScheduleManifestView:
    """How screens and exports show a adaptive schedule manifest."""

    code: str
    label: str
    limit: str
    source_text: str
    status_label: str


def to_adaptive_schedule_manifest_view(item: AdaptiveScheduleManifest) -> AdaptiveScheduleManifestView:
    return AdaptiveScheduleManifestView(
        code=truncate(item.code, 120),
        label=item.label,
        limit=str(item.limit),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_schedule_manifest_views(
    items: list[AdaptiveScheduleManifest],
) -> list[AdaptiveScheduleManifestView]:
    views: list[AdaptiveScheduleManifestView] = []
    for item in items:
        views.append(to_adaptive_schedule_manifest_view(item))
    return views


def sum_adaptive_schedule_manifest_view(view: AdaptiveScheduleManifestView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class AdaptiveScheduleManifestReport:
    """Totals of adaptive schedule manifests by source."""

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


def build_adaptive_schedule_manifest_report(
    title: str,
    items: list[AdaptiveScheduleManifest],
    clock: Clock,
) -> AdaptiveScheduleManifestReport:
    groups: dict[str, list[AdaptiveScheduleManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveScheduleManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveScheduleManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_schedule_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_schedule_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6237.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6237.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_schedule_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_legacy_cell_run_cycles_for_manifest(items: list[LegacyCellRunCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_adaptive_schedule_manifests_from_cycle(
    items: list[LegacyCellRunCycle],
) -> list[AdaptiveScheduleManifest]:
    out: list[AdaptiveScheduleManifest] = []
    for item in items:
        derived = new_adaptive_schedule_manifest(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_adaptive_schedule_manifest(item: AdaptiveScheduleManifest) -> str:
    return adaptive_cell_run_override_bucket(item.measured_value())
