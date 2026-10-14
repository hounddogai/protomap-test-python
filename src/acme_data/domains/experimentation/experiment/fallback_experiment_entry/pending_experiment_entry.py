"""Pending experiment entries: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.snapshot.scheduled_exposure_snapshot import (
    ScheduledExposureSnapshot,
    scheduled_exposure_snapshot_weight,
)
from acme_data.domains.experimentation.metric.legacy_metric_exception.legacy_metric_exception import (
    LegacyMetricException,
)
from acme_data.domains.experimentation.metric.legacy_metric_exception.strict_metric_milestone import (
    strict_metric_milestone_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class PendingExperimentEntryStatus(StrEnum):
    """Where a pending experiment entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingExperimentEntry:
    """One pending experiment entry, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    amount: float
    summary: str
    status: PendingExperimentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExperimentEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingExperimentEntryStatus) -> bool:
        match self.status:
            case PendingExperimentEntryStatus.OPEN:
                match next_:
                    case PendingExperimentEntryStatus.REOPENED:
                        return True
                return False
            case PendingExperimentEntryStatus.IN_REVIEW:
                return next_ == PendingExperimentEntryStatus.RESOLVED
            case PendingExperimentEntryStatus.RESOLVED:
                return next_ == PendingExperimentEntryStatus.ARCHIVED
            case PendingExperimentEntryStatus.REOPENED:
                match next_:
                    case PendingExperimentEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingExperimentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending experiment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.amount * self.drift, 2)

    def copy(self) -> PendingExperimentEntry:
        return PendingExperimentEntry(
            code=self.code,
            name=self.name,
            drift=self.drift,
            amount=self.amount,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_experiment_entry(code: str, name: str) -> PendingExperimentEntry:
    """Starts a pending experiment entry in status open."""
    return PendingExperimentEntry(
        code=code,
        name=name,
        drift=0.0,
        amount=0.0,
        summary="",
        status=PendingExperimentEntryStatus.OPEN,
    )


class PendingExperimentEntryStore(Protocol):
    """Keeps pending experiment entries by code."""

    def find(self, code: str) -> PendingExperimentEntry | None: ...

    def save(self, item: PendingExperimentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExperimentEntry]: ...


@dataclass
class MemoryPendingExperimentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExperimentEntry]
    order: list[str]

    def find(self, code: str) -> PendingExperimentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExperimentEntry) -> None:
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

    def list(self) -> list[PendingExperimentEntry]:
        out: list[PendingExperimentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_experiment_entry_store() -> PendingExperimentEntryStore:
    return MemoryPendingExperimentEntryStore(items={}, order=[])


@dataclass
class CachedPendingExperimentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExperimentEntryStore
    entries: dict[str, PendingExperimentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExperimentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExperimentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExperimentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExperimentEntry]:
        return self.inner.list()


def new_cached_pending_experiment_entry_store(
    inner: MemoryPendingExperimentEntryStore,
    ttl: int,
    clock: Clock,
) -> PendingExperimentEntryStore:
    return CachedPendingExperimentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExperimentEntryQuery:
    """Selects pending experiment entries. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExperimentEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExperimentEntry]) -> list[PendingExperimentEntry]:
        matched: list[PendingExperimentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_experiment_entries(
    store: PendingExperimentEntryStore,
    query: PendingExperimentEntryQuery,
) -> list[PendingExperimentEntry]:
    return query.apply(store.list())


@dataclass
class PendingExperimentEntryView:
    """How screens and exports show a pending experiment entry."""

    code: str
    name_text: str
    drift: str
    amount: str
    summary: str
    status_label: str


def to_pending_experiment_entry_view(item: PendingExperimentEntry) -> PendingExperimentEntryView:
    return PendingExperimentEntryView(
        code=item.code,
        name_text=truncate(item.name, 64),
        drift=format(item.drift, ".2f"),
        amount=format(item.amount, ".2f"),
        summary=truncate(item.summary, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_experiment_entry_views(items: list[PendingExperimentEntry]) -> list[PendingExperimentEntryView]:
    views: list[PendingExperimentEntryView] = []
    for item in items:
        views.append(to_pending_experiment_entry_view(item))
    return views


def sum_pending_experiment_entry_view(view: PendingExperimentEntryView) -> float:
    parsed_drift = float(view.drift)
    parsed_amount = float(view.amount)
    return parsed_drift + parsed_amount


def normalize_pending_experiment_entry_code(code: str) -> str:
    """Puts a pending experiment entry code in its canonical PEE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEE-"):
        return clean
    return f"PEE-{clean.replace(' ', '-')}"


def classify_pending_experiment_entry(score: float) -> str:
    """Names the band a pending experiment entry score falls in."""
    if score < 18.6:
        return "medium"
    if score < 39.7:
        return "high"
    return "low"


def summarize_legacy_metric_exceptions_for_entry(items: list[LegacyMetricException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_pending_experiment_entries_from_exception(
    items: list[LegacyMetricException],
) -> list[PendingExperimentEntry]:
    out: list[PendingExperimentEntry] = []
    for item in items:
        derived = new_pending_experiment_entry(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_pending_experiment_entry(item: PendingExperimentEntry) -> str:
    return strict_metric_milestone_bucket(item.adjusted_exposure())


def summarize_scheduled_exposure_snapshots_for_entry(items: list[ScheduledExposureSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_pending_experiment_entries_from_snapshot(
    items: list[ScheduledExposureSnapshot],
) -> list[PendingExperimentEntry]:
    out: list[PendingExperimentEntry] = []
    for item in items:
        derived = new_pending_experiment_entry(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_pending_experiment_entry(item: PendingExperimentEntry) -> float:
    return scheduled_exposure_snapshot_weight(6, True)
