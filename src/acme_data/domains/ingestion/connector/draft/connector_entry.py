"""Connector entries: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorEntryStatus(StrEnum):
    """Where a connector entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConnectorEntry:
    """A connector entry as the connector team keeps it."""

    code: str
    name: str
    partition: str
    owner_id: str
    priority: int
    external_ref: str
    status: ConnectorEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConnectorEntryStatus) -> bool:
        match self.status:
            case ConnectorEntryStatus.OPEN:
                return next_ == ConnectorEntryStatus.RESOLVED or next_ == ConnectorEntryStatus.REOPENED
            case ConnectorEntryStatus.IN_REVIEW:
                match next_:
                    case ConnectorEntryStatus.RESOLVED | ConnectorEntryStatus.ARCHIVED:
                        return True
                return False
            case ConnectorEntryStatus.RESOLVED:
                match next_:
                    case ConnectorEntryStatus.REOPENED | ConnectorEntryStatus.ARCHIVED:
                        return True
                return False
            case ConnectorEntryStatus.REOPENED:
                match next_:
                    case ConnectorEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> ConnectorEntry:
        return ConnectorEntry(
            code=self.code,
            name=self.name,
            partition=self.partition,
            owner_id=self.owner_id,
            priority=self.priority,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_connector_entry(code: str, name: str) -> ConnectorEntry:
    """Starts a connector entry in status open."""
    return ConnectorEntry(
        code=code,
        name=name,
        partition="",
        owner_id="",
        priority=0,
        external_ref="",
        status=ConnectorEntryStatus.OPEN,
    )


class ConnectorEntryStore(Protocol):
    """Keeps connector entries by code."""

    def find(self, code: str) -> ConnectorEntry | None: ...

    def save(self, item: ConnectorEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorEntry]: ...


@dataclass
class MemoryConnectorEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorEntry]
    order: list[str]

    def find(self, code: str) -> ConnectorEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorEntry) -> None:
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

    def list(self) -> list[ConnectorEntry]:
        out: list[ConnectorEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_entry_store() -> ConnectorEntryStore:
    return MemoryConnectorEntryStore(items={}, order=[])


@dataclass
class CachedConnectorEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorEntryStore
    entries: dict[str, ConnectorEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorEntry]:
        return self.inner.list()


def new_cached_connector_entry_store(
    inner: MemoryConnectorEntryStore,
    ttl: int,
    clock: Clock,
) -> ConnectorEntryStore:
    return CachedConnectorEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorEntryQuery:
    """Selects connector entries. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorEntry]) -> list[ConnectorEntry]:
        matched: list[ConnectorEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_entries(store: ConnectorEntryStore, query: ConnectorEntryQuery) -> list[ConnectorEntry]:
    return query.apply(store.list())


@dataclass
class ConnectorEntryReport:
    """Totals of connector entries by name."""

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


def build_connector_entry_report(title: str, items: list[ConnectorEntry], clock: Clock) -> ConnectorEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_connector_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_connector_entry_code(code: str) -> str:
    """Puts a connector entry code in its canonical CE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CE-"):
        return clean
    return f"CE-{clean.replace(' ', '-')}"


def connector_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def connector_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5854.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5854.0:
            break
        spent += amount
        accepted += 1
    return accepted
