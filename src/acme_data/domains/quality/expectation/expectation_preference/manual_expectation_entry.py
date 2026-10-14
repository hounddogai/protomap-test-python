"""Manual expectation entries: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.proposal.primary_incident_proposal import (
    PrimaryIncidentProposal,
    normalize_primary_incident_proposal_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualExpectationEntryStatus(StrEnum):
    """Where a manual expectation entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualExpectationEntry:
    """One manual expectation entry, with what the planners need to act on it."""

    code: str
    name: str
    ends_at: int
    description: str
    attributes: dict[str, str]
    quantity: int
    owner_id: str
    status: ManualExpectationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExpectationEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualExpectationEntryStatus) -> bool:
        match self.status:
            case ManualExpectationEntryStatus.IDLE:
                return next_ == ManualExpectationEntryStatus.DRAINING or next_ == ManualExpectationEntryStatus.STOPPED
            case ManualExpectationEntryStatus.WARMING:
                return next_ == ManualExpectationEntryStatus.READY or next_ == ManualExpectationEntryStatus.STOPPED
            case ManualExpectationEntryStatus.READY:
                match next_:
                    case ManualExpectationEntryStatus.DRAINING | ManualExpectationEntryStatus.STOPPED:
                        return True
                return False
            case ManualExpectationEntryStatus.DRAINING:
                return next_ == ManualExpectationEntryStatus.STOPPED
        return False

    def move_to(self, next_: ManualExpectationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual expectation entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(float(self.quantity) * float(self.ends_at), 2)

    def copy(self) -> ManualExpectationEntry:
        return ManualExpectationEntry(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            description=self.description,
            attributes=self.attributes,
            quantity=self.quantity,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_expectation_entry(code: str, name: str) -> ManualExpectationEntry:
    """Starts a manual expectation entry in status idle."""
    return ManualExpectationEntry(
        code=code,
        name=name,
        ends_at=0,
        description="",
        attributes={},
        quantity=0,
        owner_id="",
        status=ManualExpectationEntryStatus.IDLE,
    )


class ManualExpectationEntryStore(Protocol):
    """Keeps manual expectation entries by code."""

    def find(self, code: str) -> ManualExpectationEntry | None: ...

    def save(self, item: ManualExpectationEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExpectationEntry]: ...


@dataclass
class MemoryManualExpectationEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExpectationEntry]
    order: list[str]

    def find(self, code: str) -> ManualExpectationEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExpectationEntry) -> None:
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

    def list(self) -> list[ManualExpectationEntry]:
        out: list[ManualExpectationEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_expectation_entry_store() -> ManualExpectationEntryStore:
    return MemoryManualExpectationEntryStore(items={}, order=[])


@dataclass
class CachedManualExpectationEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExpectationEntryStore
    entries: dict[str, ManualExpectationEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExpectationEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExpectationEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExpectationEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExpectationEntry]:
        return self.inner.list()


def new_cached_manual_expectation_entry_store(
    inner: MemoryManualExpectationEntryStore,
    ttl: int,
    clock: Clock,
) -> ManualExpectationEntryStore:
    return CachedManualExpectationEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExpectationEntryQuery:
    """Selects manual expectation entries. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExpectationEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExpectationEntry]) -> list[ManualExpectationEntry]:
        matched: list[ManualExpectationEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_expectation_entries(
    store: ManualExpectationEntryStore,
    query: ManualExpectationEntryQuery,
) -> list[ManualExpectationEntry]:
    return query.apply(store.list())


@dataclass
class ManualExpectationEntryView:
    """How screens and exports show a manual expectation entry."""

    code: str
    name: str
    ends_at: str
    description: str
    quantity: str
    owner_id_text: str
    status_label: str


def to_manual_expectation_entry_view(item: ManualExpectationEntry) -> ManualExpectationEntryView:
    return ManualExpectationEntryView(
        code=item.code,
        name=item.name,
        ends_at=str(item.ends_at),
        description=item.description,
        quantity=str(item.quantity),
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_expectation_entry_views(items: list[ManualExpectationEntry]) -> list[ManualExpectationEntryView]:
    views: list[ManualExpectationEntryView] = []
    for item in items:
        views.append(to_manual_expectation_entry_view(item))
    return views


def sum_manual_expectation_entry_view(view: ManualExpectationEntryView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_quantity = int(view.quantity)
    return float(parsed_ends_at) + float(parsed_quantity)


@dataclass
class ManualExpectationEntryReport:
    """Totals of manual expectation entries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_manual_expectation_entry_report(
    title: str,
    items: list[ManualExpectationEntry],
    clock: Clock,
) -> ManualExpectationEntryReport:
    groups: dict[str, list[ManualExpectationEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualExpectationEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ManualExpectationEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_manual_expectation_entry(score: float) -> str:
    """Names the band a manual expectation entry score falls in."""
    if score < 12.1:
        return "high"
    if score < 91.0:
        return "medium"
    return "watch"


def manual_expectation_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_primary_incident_proposals_for_entry(items: list[PrimaryIncidentProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_manual_expectation_entries_from_proposal(
    items: list[PrimaryIncidentProposal],
) -> list[ManualExpectationEntry]:
    out: list[ManualExpectationEntry] = []
    for item in items:
        derived = new_manual_expectation_entry(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def project_manual_expectation_entry(item: ManualExpectationEntry) -> str:
    return normalize_primary_incident_proposal_code(item.code)
