"""Scheduled quarantine windows: the record, its stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.incident_exception.incident_group import incident_group_weight
from acme_data.domains.quality.incident.incident_exception.scheduled_incident_exception import (
    ScheduledIncidentException,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledQuarantineWindowStatus(StrEnum):
    """Where a scheduled quarantine window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledQuarantineWindow:
    """A scheduled quarantine window. Its code is unique within a tenant."""

    code: str
    label: str
    pinned: bool
    sample_rate: float
    freshness_hours: int
    timezone: str
    capacity: int
    created_at: int
    ends_at: int
    contact_email: str
    accuracy: float
    status: ScheduledQuarantineWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQuarantineWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledQuarantineWindowStatus) -> bool:
        match self.status:
            case ScheduledQuarantineWindowStatus.DRAFT:
                match next_:
                    case ScheduledQuarantineWindowStatus.PENDING | ScheduledQuarantineWindowStatus.ACTIVE:
                        return True
                return False
            case ScheduledQuarantineWindowStatus.PENDING:
                match next_:
                    case ScheduledQuarantineWindowStatus.ACTIVE | ScheduledQuarantineWindowStatus.CLOSED:
                        return True
                return False
            case ScheduledQuarantineWindowStatus.ACTIVE:
                match next_:
                    case ScheduledQuarantineWindowStatus.SUSPENDED:
                        return True
                return False
            case ScheduledQuarantineWindowStatus.SUSPENDED:
                match next_:
                    case ScheduledQuarantineWindowStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledQuarantineWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled quarantine window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'scheduled quarantine window'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.sample_rate * float(self.created_at), 2)

    def copy(self) -> ScheduledQuarantineWindow:
        return ScheduledQuarantineWindow(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            capacity=self.capacity,
            created_at=self.created_at,
            ends_at=self.ends_at,
            contact_email=self.contact_email,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_quarantine_window(code: str, label: str) -> ScheduledQuarantineWindow:
    """Starts a scheduled quarantine window in status draft."""
    return ScheduledQuarantineWindow(
        code=code,
        label=label,
        pinned=False,
        sample_rate=0.0,
        freshness_hours=0,
        timezone="",
        capacity=0,
        created_at=0,
        ends_at=0,
        contact_email="",
        accuracy=0.0,
        status=ScheduledQuarantineWindowStatus.DRAFT,
    )


class ScheduledQuarantineWindowStore(Protocol):
    """Keeps scheduled quarantine windows by code."""

    def find(self, code: str) -> ScheduledQuarantineWindow | None: ...

    def save(self, item: ScheduledQuarantineWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQuarantineWindow]: ...


@dataclass
class MemoryScheduledQuarantineWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQuarantineWindow]
    order: list[str]

    def find(self, code: str) -> ScheduledQuarantineWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQuarantineWindow) -> None:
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

    def list(self) -> list[ScheduledQuarantineWindow]:
        out: list[ScheduledQuarantineWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_quarantine_window_store() -> ScheduledQuarantineWindowStore:
    return MemoryScheduledQuarantineWindowStore(items={}, order=[])


@dataclass
class CachedScheduledQuarantineWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQuarantineWindowStore
    entries: dict[str, ScheduledQuarantineWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQuarantineWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQuarantineWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQuarantineWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQuarantineWindow]:
        return self.inner.list()


def new_cached_scheduled_quarantine_window_store(
    inner: MemoryScheduledQuarantineWindowStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQuarantineWindowStore:
    return CachedScheduledQuarantineWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQuarantineWindowQuery:
    """Selects scheduled quarantine windows. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQuarantineWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQuarantineWindow]) -> list[ScheduledQuarantineWindow]:
        matched: list[ScheduledQuarantineWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_quarantine_windows(
    store: ScheduledQuarantineWindowStore,
    query: ScheduledQuarantineWindowQuery,
) -> list[ScheduledQuarantineWindow]:
    return query.apply(store.list())


@dataclass
class ScheduledQuarantineWindowView:
    """How screens and exports show a scheduled quarantine window."""

    code: str
    label_text: str
    pinned: str
    sample_rate: str
    freshness_hours_text: str
    timezone: str
    capacity: str
    created_at: str
    ends_at: str
    contact_email_text: str
    accuracy_text: str
    status_label: str


def to_scheduled_quarantine_window_view(item: ScheduledQuarantineWindow) -> ScheduledQuarantineWindowView:
    return ScheduledQuarantineWindowView(
        code=truncate(item.code, 120),
        label_text=item.label,
        pinned=f"{item.pinned}",
        sample_rate=format(item.sample_rate, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        timezone=item.timezone,
        capacity=str(item.capacity),
        created_at=str(item.created_at),
        ends_at=str(item.ends_at),
        contact_email_text=item.contact_email,
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_quarantine_window_views(
    items: list[ScheduledQuarantineWindow],
) -> list[ScheduledQuarantineWindowView]:
    views: list[ScheduledQuarantineWindowView] = []
    for item in items:
        views.append(to_scheduled_quarantine_window_view(item))
    return views


def sum_scheduled_quarantine_window_view(view: ScheduledQuarantineWindowView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_capacity = int(view.capacity)
    return parsed_sample_rate + float(parsed_freshness_hours) + float(parsed_capacity)


@dataclass
class ScheduledQuarantineWindowReport:
    """Totals of scheduled quarantine windows by label."""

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


def build_scheduled_quarantine_window_report(
    title: str,
    items: list[ScheduledQuarantineWindow],
    clock: Clock,
) -> ScheduledQuarantineWindowReport:
    groups: dict[str, list[ScheduledQuarantineWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledQuarantineWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return ScheduledQuarantineWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_scheduled_quarantine_window_code(code: str) -> str:
    """Puts a scheduled quarantine window code in its canonical SQW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQW-"):
        return clean
    return f"SQW-{clean.replace(' ', '-')}"


def scheduled_quarantine_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def scheduled_quarantine_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36187.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36187.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_incident_exceptions_for_window(items: list[ScheduledIncidentException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_scheduled_quarantine_windows_from_exception(
    items: list[ScheduledIncidentException],
) -> list[ScheduledQuarantineWindow]:
    out: list[ScheduledQuarantineWindow] = []
    for item in items:
        derived = new_scheduled_quarantine_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_scheduled_quarantine_window(item: ScheduledQuarantineWindow) -> float:
    return incident_group_weight(1, True)
