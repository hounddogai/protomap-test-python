"""Weighted incident ledgers: the record, its stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedIncidentLedgerStatus(StrEnum):
    """Where a weighted incident ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedIncidentLedger:
    """A weighted incident ledger as the incident team keeps it."""

    code: str
    label: str
    limit: int
    schema_version: int
    quantity: int
    cost: float
    starts_at: int
    channel: str
    window_days: int
    archived: bool
    column: str
    status: WeightedIncidentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIncidentLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedIncidentLedgerStatus) -> bool:
        match self.status:
            case WeightedIncidentLedgerStatus.IDLE:
                return next_ == WeightedIncidentLedgerStatus.WARMING
            case WeightedIncidentLedgerStatus.WARMING:
                return next_ == WeightedIncidentLedgerStatus.READY
            case WeightedIncidentLedgerStatus.READY:
                match next_:
                    case WeightedIncidentLedgerStatus.STOPPED:
                        return True
                return False
            case WeightedIncidentLedgerStatus.DRAINING:
                return next_ == WeightedIncidentLedgerStatus.STOPPED
        return False

    def move_to(self, next_: WeightedIncidentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted incident ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(float(self.starts_at) - float(self.schema_version), 2)

    def copy(self) -> WeightedIncidentLedger:
        return WeightedIncidentLedger(
            code=self.code,
            label=self.label,
            limit=self.limit,
            schema_version=self.schema_version,
            quantity=self.quantity,
            cost=self.cost,
            starts_at=self.starts_at,
            channel=self.channel,
            window_days=self.window_days,
            archived=self.archived,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_incident_ledger(code: str, label: str) -> WeightedIncidentLedger:
    """Starts a weighted incident ledger in status idle."""
    return WeightedIncidentLedger(
        code=code,
        label=label,
        limit=0,
        schema_version=0,
        quantity=0,
        cost=0.0,
        starts_at=0,
        channel="",
        window_days=0,
        archived=False,
        column="",
        status=WeightedIncidentLedgerStatus.IDLE,
    )


class WeightedIncidentLedgerStore(Protocol):
    """Keeps weighted incident ledgers by code."""

    def find(self, code: str) -> WeightedIncidentLedger | None: ...

    def save(self, item: WeightedIncidentLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIncidentLedger]: ...


@dataclass
class MemoryWeightedIncidentLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIncidentLedger]
    order: list[str]

    def find(self, code: str) -> WeightedIncidentLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIncidentLedger) -> None:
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

    def list(self) -> list[WeightedIncidentLedger]:
        out: list[WeightedIncidentLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_incident_ledger_store() -> WeightedIncidentLedgerStore:
    return MemoryWeightedIncidentLedgerStore(items={}, order=[])


@dataclass
class CachedWeightedIncidentLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIncidentLedgerStore
    entries: dict[str, WeightedIncidentLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIncidentLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIncidentLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIncidentLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIncidentLedger]:
        return self.inner.list()


def new_cached_weighted_incident_ledger_store(
    inner: MemoryWeightedIncidentLedgerStore,
    ttl: int,
    clock: Clock,
) -> WeightedIncidentLedgerStore:
    return CachedWeightedIncidentLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIncidentLedgerQuery:
    """Selects weighted incident ledgers. Empty fields match all."""

    channel: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIncidentLedger) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIncidentLedger]) -> list[WeightedIncidentLedger]:
        matched: list[WeightedIncidentLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_incident_ledgers(
    store: WeightedIncidentLedgerStore,
    query: WeightedIncidentLedgerQuery,
) -> list[WeightedIncidentLedger]:
    return query.apply(store.list())


@dataclass
class WeightedIncidentLedgerView:
    """How screens and exports show a weighted incident ledger."""

    code: str
    label: str
    limit_text: str
    schema_version: str
    quantity: str
    cost: str
    starts_at: str
    channel: str
    window_days: str
    archived: str
    column: str
    status_label: str


def to_weighted_incident_ledger_view(item: WeightedIncidentLedger) -> WeightedIncidentLedgerView:
    return WeightedIncidentLedgerView(
        code=item.code,
        label=item.label,
        limit_text=str(item.limit),
        schema_version=str(item.schema_version),
        quantity=str(item.quantity),
        cost=format(item.cost, ".2f"),
        starts_at=str(item.starts_at),
        channel=item.channel,
        window_days=str(item.window_days),
        archived=f"{item.archived}",
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_incident_ledger_views(items: list[WeightedIncidentLedger]) -> list[WeightedIncidentLedgerView]:
    views: list[WeightedIncidentLedgerView] = []
    for item in items:
        views.append(to_weighted_incident_ledger_view(item))
    return views


def sum_weighted_incident_ledger_view(view: WeightedIncidentLedgerView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_schema_version = int(view.schema_version)
    parsed_quantity = int(view.quantity)
    return float(parsed_limit) + float(parsed_schema_version) + float(parsed_quantity)


def classify_weighted_incident_ledger(score: float) -> str:
    """Names the band a weighted incident ledger score falls in."""
    if score < 1.5:
        return "medium"
    if score < 3.7:
        return "critical"
    if score < 92.6:
        return "low"
    return "ok"


def weighted_incident_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_incident_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
