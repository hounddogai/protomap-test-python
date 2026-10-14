"""Incident ledgers: the record, its stores, views, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.score.primary_quarantine_mapping import (
    PrimaryQuarantineMapping,
    classify_primary_quarantine_mapping,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentLedgerStatus(StrEnum):
    """Where a incident ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IncidentLedger:
    """A incident ledger as the incident team keeps it."""

    code: str
    label: str
    accuracy: float
    priority: int
    category: str
    starts_at: int
    sample_rate: float
    null_ratio: float
    freshness_hours: int
    region: str
    ceiling: float
    status: IncidentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IncidentLedgerStatus) -> bool:
        match self.status:
            case IncidentLedgerStatus.DRAFT:
                match next_:
                    case IncidentLedgerStatus.ACTIVE:
                        return True
                return False
            case IncidentLedgerStatus.PENDING:
                return next_ == IncidentLedgerStatus.ACTIVE
            case IncidentLedgerStatus.ACTIVE:
                match next_:
                    case IncidentLedgerStatus.CLOSED:
                        return True
                return False
            case IncidentLedgerStatus.SUSPENDED:
                return next_ == IncidentLedgerStatus.CLOSED
        return False

    def move_to(self, next_: IncidentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'incident ledger'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.null_ratio + float(self.priority), 2)

    def copy(self) -> IncidentLedger:
        return IncidentLedger(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            priority=self.priority,
            category=self.category,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            null_ratio=self.null_ratio,
            freshness_hours=self.freshness_hours,
            region=self.region,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_incident_ledger(code: str, label: str) -> IncidentLedger:
    """Starts a incident ledger in status draft."""
    return IncidentLedger(
        code=code,
        label=label,
        accuracy=0.0,
        priority=0,
        category="",
        starts_at=0,
        sample_rate=0.0,
        null_ratio=0.0,
        freshness_hours=0,
        region="",
        ceiling=0.0,
        status=IncidentLedgerStatus.DRAFT,
    )


class IncidentLedgerStore(Protocol):
    """Keeps incident ledgers by code."""

    def find(self, code: str) -> IncidentLedger | None: ...

    def save(self, item: IncidentLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentLedger]: ...


@dataclass
class MemoryIncidentLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentLedger]
    order: list[str]

    def find(self, code: str) -> IncidentLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentLedger) -> None:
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

    def list(self) -> list[IncidentLedger]:
        out: list[IncidentLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_ledger_store() -> IncidentLedgerStore:
    return MemoryIncidentLedgerStore(items={}, order=[])


@dataclass
class CachedIncidentLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentLedgerStore
    entries: dict[str, IncidentLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentLedger]:
        return self.inner.list()


def new_cached_incident_ledger_store(
    inner: MemoryIncidentLedgerStore,
    ttl: int,
    clock: Clock,
) -> IncidentLedgerStore:
    return CachedIncidentLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentLedgerQuery:
    """Selects incident ledgers. Empty fields match all."""

    category: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentLedger) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentLedger]) -> list[IncidentLedger]:
        matched: list[IncidentLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_ledgers(store: IncidentLedgerStore, query: IncidentLedgerQuery) -> list[IncidentLedger]:
    return query.apply(store.list())


@dataclass
class IncidentLedgerView:
    """How screens and exports show a incident ledger."""

    code: str
    label_text: str
    accuracy_text: str
    priority: str
    category: str
    starts_at: str
    sample_rate: str
    null_ratio: str
    freshness_hours: str
    region_text: str
    ceiling_text: str
    status_label: str


def to_incident_ledger_view(item: IncidentLedger) -> IncidentLedgerView:
    return IncidentLedgerView(
        code=item.code,
        label_text=item.label,
        accuracy_text=format(item.accuracy, ".2f"),
        priority=str(item.priority),
        category=item.category,
        starts_at=str(item.starts_at),
        sample_rate=format(item.sample_rate, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        region_text=item.region,
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_ledger_views(items: list[IncidentLedger]) -> list[IncidentLedgerView]:
    views: list[IncidentLedgerView] = []
    for item in items:
        views.append(to_incident_ledger_view(item))
    return views


def sum_incident_ledger_view(view: IncidentLedgerView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_priority = int(view.priority)
    parsed_starts_at = int(view.starts_at)
    return parsed_accuracy + float(parsed_priority) + float(parsed_starts_at)


@dataclass
class IncidentLedgerReport:
    """Totals of incident ledgers by category."""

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


def build_incident_ledger_report(title: str, items: list[IncidentLedger], clock: Clock) -> IncidentLedgerReport:
    groups: dict[str, list[IncidentLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return IncidentLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_incident_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def incident_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_incident_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_quarantine_mappings_for_ledger(items: list[PrimaryQuarantineMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_incident_ledgers_from_mapping(items: list[PrimaryQuarantineMapping]) -> list[IncidentLedger]:
    out: list[IncidentLedger] = []
    for item in items:
        derived = new_incident_ledger(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_incident_ledger(item: IncidentLedger) -> str:
    return classify_primary_quarantine_mapping(item.adjusted_volume())
