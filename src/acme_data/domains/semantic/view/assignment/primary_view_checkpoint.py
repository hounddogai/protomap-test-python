"""Primary view checkpoints: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryViewCheckpointStatus(StrEnum):
    """Where a primary view checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryViewCheckpoint:
    """The record of a primary view checkpoint and its current status."""

    code: str
    label: str
    priority: int
    weight: float
    grace_days: int
    rate: float
    window_days: int
    notes: str
    archived: bool
    status: PrimaryViewCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryViewCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryViewCheckpointStatus) -> bool:
        match self.status:
            case PrimaryViewCheckpointStatus.IDLE:
                match next_:
                    case PrimaryViewCheckpointStatus.WARMING:
                        return True
                return False
            case PrimaryViewCheckpointStatus.WARMING:
                match next_:
                    case PrimaryViewCheckpointStatus.READY:
                        return True
                return False
            case PrimaryViewCheckpointStatus.READY:
                match next_:
                    case PrimaryViewCheckpointStatus.DRAINING | PrimaryViewCheckpointStatus.STOPPED:
                        return True
                return False
            case PrimaryViewCheckpointStatus.DRAINING:
                match next_:
                    case PrimaryViewCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryViewCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary view checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.priority) * float(self.window_days), 2)

    def copy(self) -> PrimaryViewCheckpoint:
        return PrimaryViewCheckpoint(
            code=self.code,
            label=self.label,
            priority=self.priority,
            weight=self.weight,
            grace_days=self.grace_days,
            rate=self.rate,
            window_days=self.window_days,
            notes=self.notes,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_view_checkpoint(code: str, label: str) -> PrimaryViewCheckpoint:
    """Starts a primary view checkpoint in status idle."""
    return PrimaryViewCheckpoint(
        code=code,
        label=label,
        priority=0,
        weight=0.0,
        grace_days=0,
        rate=0.0,
        window_days=0,
        notes="",
        archived=False,
        status=PrimaryViewCheckpointStatus.IDLE,
    )


class PrimaryViewCheckpointStore(Protocol):
    """Keeps primary view checkpoints by code."""

    def find(self, code: str) -> PrimaryViewCheckpoint | None: ...

    def save(self, item: PrimaryViewCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryViewCheckpoint]: ...


@dataclass
class MemoryPrimaryViewCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryViewCheckpoint]
    order: list[str]

    def find(self, code: str) -> PrimaryViewCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryViewCheckpoint) -> None:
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

    def list(self) -> list[PrimaryViewCheckpoint]:
        out: list[PrimaryViewCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_view_checkpoint_store() -> PrimaryViewCheckpointStore:
    return MemoryPrimaryViewCheckpointStore(items={}, order=[])


@dataclass
class CachedPrimaryViewCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryViewCheckpointStore
    entries: dict[str, PrimaryViewCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryViewCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryViewCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryViewCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryViewCheckpoint]:
        return self.inner.list()


def new_cached_primary_view_checkpoint_store(
    inner: MemoryPrimaryViewCheckpointStore,
    ttl: int,
    clock: Clock,
) -> PrimaryViewCheckpointStore:
    return CachedPrimaryViewCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryViewCheckpointQuery:
    """Selects primary view checkpoints. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryViewCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryViewCheckpoint]) -> list[PrimaryViewCheckpoint]:
        matched: list[PrimaryViewCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_view_checkpoints(
    store: PrimaryViewCheckpointStore,
    query: PrimaryViewCheckpointQuery,
) -> list[PrimaryViewCheckpoint]:
    return query.apply(store.list())


@dataclass
class PrimaryViewCheckpointReport:
    """Totals of primary view checkpoints by label."""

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


def build_primary_view_checkpoint_report(
    title: str,
    items: list[PrimaryViewCheckpoint],
    clock: Clock,
) -> PrimaryViewCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryViewCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_view_checkpoint_code(code: str) -> str:
    """Puts a primary view checkpoint code in its canonical PVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PVC-"):
        return clean
    return f"PVC-{clean.replace(' ', '-')}"


def primary_view_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_primary_view_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-view-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
