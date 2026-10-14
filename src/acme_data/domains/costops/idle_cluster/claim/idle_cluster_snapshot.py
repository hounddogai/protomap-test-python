"""Idle cluster snapshots: the record, its stores, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.template.rolling_chargeback_entry import (
    RollingChargebackEntry,
    normalize_rolling_chargeback_entry_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class IdleClusterSnapshotStatus(StrEnum):
    """Where a idle cluster snapshot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterSnapshot:
    """The record of a idle cluster snapshot and its current status."""

    code: str
    name: str
    maximum: float
    window_days: int
    updated_at: int
    starts_at: int
    source: str
    amount: float
    archived: bool
    model_id: str
    category: str
    status: IdleClusterSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterSnapshotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterSnapshotStatus) -> bool:
        match self.status:
            case IdleClusterSnapshotStatus.DRAFT:
                return next_ == IdleClusterSnapshotStatus.PENDING or next_ == IdleClusterSnapshotStatus.SUSPENDED
            case IdleClusterSnapshotStatus.PENDING:
                return next_ == IdleClusterSnapshotStatus.SUSPENDED or next_ == IdleClusterSnapshotStatus.CLOSED
            case IdleClusterSnapshotStatus.ACTIVE:
                match next_:
                    case IdleClusterSnapshotStatus.SUSPENDED:
                        return True
                return False
            case IdleClusterSnapshotStatus.SUSPENDED:
                match next_:
                    case IdleClusterSnapshotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(self.amount - float(self.window_days), 2)

    def copy(self) -> IdleClusterSnapshot:
        return IdleClusterSnapshot(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            window_days=self.window_days,
            updated_at=self.updated_at,
            starts_at=self.starts_at,
            source=self.source,
            amount=self.amount,
            archived=self.archived,
            model_id=self.model_id,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_idle_cluster_snapshot(code: str, name: str) -> IdleClusterSnapshot:
    """Starts a idle cluster snapshot in status draft."""
    return IdleClusterSnapshot(
        code=code,
        name=name,
        maximum=0.0,
        window_days=0,
        updated_at=0,
        starts_at=0,
        source="",
        amount=0.0,
        archived=False,
        model_id="",
        category="",
        status=IdleClusterSnapshotStatus.DRAFT,
    )


class IdleClusterSnapshotStore(Protocol):
    """Keeps idle cluster snapshots by code."""

    def find(self, code: str) -> IdleClusterSnapshot | None: ...

    def save(self, item: IdleClusterSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterSnapshot]: ...


@dataclass
class MemoryIdleClusterSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterSnapshot]
    order: list[str]

    def find(self, code: str) -> IdleClusterSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterSnapshot) -> None:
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

    def list(self) -> list[IdleClusterSnapshot]:
        out: list[IdleClusterSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_snapshot_store() -> IdleClusterSnapshotStore:
    return MemoryIdleClusterSnapshotStore(items={}, order=[])


@dataclass
class CachedIdleClusterSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterSnapshotStore
    entries: dict[str, IdleClusterSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterSnapshot]:
        return self.inner.list()


def new_cached_idle_cluster_snapshot_store(
    inner: MemoryIdleClusterSnapshotStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterSnapshotStore:
    return CachedIdleClusterSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterSnapshotQuery:
    """Selects idle cluster snapshots. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterSnapshot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterSnapshot]) -> list[IdleClusterSnapshot]:
        matched: list[IdleClusterSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_snapshots(
    store: IdleClusterSnapshotStore,
    query: IdleClusterSnapshotQuery,
) -> list[IdleClusterSnapshot]:
    return query.apply(store.list())


@dataclass
class IdleClusterSnapshotView:
    """How screens and exports show a idle cluster snapshot."""

    code: str
    name: str
    maximum: str
    window_days: str
    updated_at_text: str
    starts_at: str
    source: str
    amount_text: str
    archived: str
    model_id: str
    category: str
    status_label: str


def to_idle_cluster_snapshot_view(item: IdleClusterSnapshot) -> IdleClusterSnapshotView:
    return IdleClusterSnapshotView(
        code=item.code,
        name=truncate(item.name, 40),
        maximum=format(item.maximum, ".2f"),
        window_days=str(item.window_days),
        updated_at_text=str(item.updated_at),
        starts_at=str(item.starts_at),
        source=item.source,
        amount_text=format(item.amount, ".2f"),
        archived=f"{item.archived}",
        model_id=item.model_id,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_snapshot_views(items: list[IdleClusterSnapshot]) -> list[IdleClusterSnapshotView]:
    views: list[IdleClusterSnapshotView] = []
    for item in items:
        views.append(to_idle_cluster_snapshot_view(item))
    return views


def sum_idle_cluster_snapshot_view(view: IdleClusterSnapshotView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_window_days = int(view.window_days)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_maximum + float(parsed_window_days) + float(parsed_updated_at)


def normalize_idle_cluster_snapshot_code(code: str) -> str:
    """Puts a idle cluster snapshot code in its canonical ICS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICS-"):
        return clean
    return f"ICS-{clean.replace(' ', '-')}"


def idle_cluster_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_idle_cluster_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def idle_cluster_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10399.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10399.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_chargeback_entries_for_snapshot(items: list[RollingChargebackEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_idle_cluster_snapshots_from_entry(items: list[RollingChargebackEntry]) -> list[IdleClusterSnapshot]:
    out: list[IdleClusterSnapshot] = []
    for item in items:
        derived = new_idle_cluster_snapshot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_idle_cluster_snapshot(item: IdleClusterSnapshot) -> str:
    return normalize_rolling_chargeback_entry_code(item.code)
