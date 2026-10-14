"""Retention snapshots: the record, its stores, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.plan.retention_summary import RetentionSummary, retention_summary_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionSnapshotStatus(StrEnum):
    """Where a retention snapshot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RetentionSnapshot:
    """One retention snapshot, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    priority: int
    score: float
    revision: int
    margin: float
    status: RetentionSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionSnapshotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionSnapshotStatus) -> bool:
        match self.status:
            case RetentionSnapshotStatus.REQUESTED:
                return next_ == RetentionSnapshotStatus.GRANTED
            case RetentionSnapshotStatus.GRANTED:
                match next_:
                    case RetentionSnapshotStatus.REVOKED | RetentionSnapshotStatus.EXPIRED:
                        return True
                return False
            case RetentionSnapshotStatus.REVOKED:
                match next_:
                    case RetentionSnapshotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'retention snapshot'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.revision) - float(self.priority), 2)

    def copy(self) -> RetentionSnapshot:
        return RetentionSnapshot(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            score=self.score,
            revision=self.revision,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_snapshot(code: str, name: str) -> RetentionSnapshot:
    """Starts a retention snapshot in status requested."""
    return RetentionSnapshot(
        code=code,
        name=name,
        freshness_hours=0,
        priority=0,
        score=0.0,
        revision=0,
        margin=0.0,
        status=RetentionSnapshotStatus.REQUESTED,
    )


class RetentionSnapshotStore(Protocol):
    """Keeps retention snapshots by code."""

    def find(self, code: str) -> RetentionSnapshot | None: ...

    def save(self, item: RetentionSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionSnapshot]: ...


@dataclass
class MemoryRetentionSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionSnapshot]
    order: list[str]

    def find(self, code: str) -> RetentionSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionSnapshot) -> None:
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

    def list(self) -> list[RetentionSnapshot]:
        out: list[RetentionSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_snapshot_store() -> RetentionSnapshotStore:
    return MemoryRetentionSnapshotStore(items={}, order=[])


@dataclass
class CachedRetentionSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionSnapshotStore
    entries: dict[str, RetentionSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionSnapshot]:
        return self.inner.list()


def new_cached_retention_snapshot_store(
    inner: MemoryRetentionSnapshotStore,
    ttl: int,
    clock: Clock,
) -> RetentionSnapshotStore:
    return CachedRetentionSnapshotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionSnapshotQuery:
    """Selects retention snapshots. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionSnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionSnapshot]) -> list[RetentionSnapshot]:
        matched: list[RetentionSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_snapshots(
    store: RetentionSnapshotStore,
    query: RetentionSnapshotQuery,
) -> list[RetentionSnapshot]:
    return query.apply(store.list())


@dataclass
class RetentionSnapshotReport:
    """Totals of retention snapshots by name."""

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


def build_retention_snapshot_report(
    title: str,
    items: list[RetentionSnapshot],
    clock: Clock,
) -> RetentionSnapshotReport:
    groups: dict[str, list[RetentionSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return RetentionSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def retention_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def retention_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_retention_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def retention_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63742.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63742.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_retention_summaries_for_snapshot(items: list[RetentionSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_retention_snapshots_from_summary(items: list[RetentionSummary]) -> list[RetentionSnapshot]:
    out: list[RetentionSnapshot] = []
    for item in items:
        derived = new_retention_snapshot(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def plan_retention_snapshot(item: RetentionSnapshot) -> str:
    return retention_summary_bucket(item.weighted_total())
