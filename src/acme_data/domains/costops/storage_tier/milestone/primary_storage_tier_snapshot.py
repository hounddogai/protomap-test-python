"""Primary storage tier snapshots: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.batch.primary_idle_cluster_reservation import (
    PrimaryIdleClusterReservation,
    normalize_primary_idle_cluster_reservation_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryStorageTierSnapshotStatus(StrEnum):
    """Where a primary storage tier snapshot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryStorageTierSnapshot:
    """The record of a primary storage tier snapshot and its current status."""

    code: str
    title: str
    margin: float
    cost: float
    archived: bool
    column: str
    summary: str
    status: PrimaryStorageTierSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryStorageTierSnapshotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryStorageTierSnapshotStatus) -> bool:
        match self.status:
            case PrimaryStorageTierSnapshotStatus.IDLE:
                return next_ == PrimaryStorageTierSnapshotStatus.READY or next_ == PrimaryStorageTierSnapshotStatus.STOPPED
            case PrimaryStorageTierSnapshotStatus.WARMING:
                return next_ == PrimaryStorageTierSnapshotStatus.READY or next_ == PrimaryStorageTierSnapshotStatus.DRAINING
            case PrimaryStorageTierSnapshotStatus.READY:
                match next_:
                    case PrimaryStorageTierSnapshotStatus.DRAINING:
                        return True
                return False
            case PrimaryStorageTierSnapshotStatus.DRAINING:
                return next_ == PrimaryStorageTierSnapshotStatus.STOPPED
        return False

    def move_to(self, next_: PrimaryStorageTierSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary storage tier snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(self.margin - self.cost, 2)

    def copy(self) -> PrimaryStorageTierSnapshot:
        return PrimaryStorageTierSnapshot(
            code=self.code,
            title=self.title,
            margin=self.margin,
            cost=self.cost,
            archived=self.archived,
            column=self.column,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_storage_tier_snapshot(code: str, title: str) -> PrimaryStorageTierSnapshot:
    """Starts a primary storage tier snapshot in status idle."""
    return PrimaryStorageTierSnapshot(
        code=code,
        title=title,
        margin=0.0,
        cost=0.0,
        archived=False,
        column="",
        summary="",
        status=PrimaryStorageTierSnapshotStatus.IDLE,
    )


class PrimaryStorageTierSnapshotRule(Protocol):
    """A rule a primary storage tier snapshot must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryStorageTierSnapshot) -> list[str]: ...


@dataclass
class PrimaryStorageTierSnapshotMarginRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryStorageTierSnapshot) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryStorageTierSnapshotColumnLengthRule:
    max_length: int

    def check(self, item: PrimaryStorageTierSnapshot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryStorageTierSnapshotRequiredTitleRule:
    message: str

    def check(self, item: PrimaryStorageTierSnapshot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStorageTierSnapshotRequiredCodeRule:
    message: str

    def check(self, item: PrimaryStorageTierSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStorageTierSnapshotArchivedGuardRule:
    limit: float

    def check(self, item: PrimaryStorageTierSnapshot) -> list[str]:
        if item.archived and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while archived"]
        return []


@dataclass
class PrimaryStorageTierSnapshotRequiredSummaryRule:
    message: str

    def check(self, item: PrimaryStorageTierSnapshot) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryStorageTierSnapshotValidator:
    """Runs every rule of a primary storage tier snapshot."""

    rules: list[PrimaryStorageTierSnapshotRule]

    def validate(self, item: PrimaryStorageTierSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryStorageTierSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryStorageTierSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_storage_tier_snapshot_validator() -> PrimaryStorageTierSnapshotValidator:
    return PrimaryStorageTierSnapshotValidator(
        rules=[PrimaryStorageTierSnapshotMarginRangeRule(min=8.8, max=782.3), PrimaryStorageTierSnapshotColumnLengthRule(max_length=255), PrimaryStorageTierSnapshotRequiredTitleRule(message="primary storage tier snapshot needs an entry"), PrimaryStorageTierSnapshotRequiredCodeRule(message="primary storage tier snapshot needs an entry"), PrimaryStorageTierSnapshotArchivedGuardRule(limit=6.6), PrimaryStorageTierSnapshotRequiredSummaryRule(message="primary storage tier snapshot needs an entry")],
    )


class PrimaryStorageTierSnapshotStore(Protocol):
    """Keeps primary storage tier snapshots by code."""

    def find(self, code: str) -> PrimaryStorageTierSnapshot | None: ...

    def save(self, item: PrimaryStorageTierSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryStorageTierSnapshot]: ...


@dataclass
class MemoryPrimaryStorageTierSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryStorageTierSnapshot]
    order: list[str]

    def find(self, code: str) -> PrimaryStorageTierSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryStorageTierSnapshot) -> None:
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

    def list(self) -> list[PrimaryStorageTierSnapshot]:
        out: list[PrimaryStorageTierSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_storage_tier_snapshot_store() -> PrimaryStorageTierSnapshotStore:
    return MemoryPrimaryStorageTierSnapshotStore(items={}, order=[])


@dataclass
class CachedPrimaryStorageTierSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryStorageTierSnapshotStore
    entries: dict[str, PrimaryStorageTierSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryStorageTierSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryStorageTierSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryStorageTierSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryStorageTierSnapshot]:
        return self.inner.list()


def new_cached_primary_storage_tier_snapshot_store(
    inner: MemoryPrimaryStorageTierSnapshotStore,
    ttl: int,
    clock: Clock,
) -> PrimaryStorageTierSnapshotStore:
    return CachedPrimaryStorageTierSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryStorageTierSnapshotQuery:
    """Selects primary storage tier snapshots. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryStorageTierSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryStorageTierSnapshot]) -> list[PrimaryStorageTierSnapshot]:
        matched: list[PrimaryStorageTierSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_storage_tier_snapshots(
    store: PrimaryStorageTierSnapshotStore,
    query: PrimaryStorageTierSnapshotQuery,
) -> list[PrimaryStorageTierSnapshot]:
    return query.apply(store.list())


@dataclass
class PrimaryStorageTierSnapshotView:
    """How screens and exports show a primary storage tier snapshot."""

    code: str
    title: str
    margin_text: str
    cost: str
    archived_text: str
    column_text: str
    summary_text: str
    status_label: str


def to_primary_storage_tier_snapshot_view(item: PrimaryStorageTierSnapshot) -> PrimaryStorageTierSnapshotView:
    return PrimaryStorageTierSnapshotView(
        code=truncate(item.code, 120),
        title=item.title,
        margin_text=format(item.margin, ".2f"),
        cost=format(item.cost, ".2f"),
        archived_text=f"{item.archived}",
        column_text=item.column,
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_primary_storage_tier_snapshot_views(
    items: list[PrimaryStorageTierSnapshot],
) -> list[PrimaryStorageTierSnapshotView]:
    views: list[PrimaryStorageTierSnapshotView] = []
    for item in items:
        views.append(to_primary_storage_tier_snapshot_view(item))
    return views


def sum_primary_storage_tier_snapshot_view(view: PrimaryStorageTierSnapshotView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_cost = float(view.cost)
    return parsed_margin + parsed_cost


@dataclass
class PrimaryStorageTierSnapshotReport:
    """Totals of primary storage tier snapshots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_storage_tier_snapshot_report(
    title: str,
    items: list[PrimaryStorageTierSnapshot],
    clock: Clock,
) -> PrimaryStorageTierSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryStorageTierSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryStorageTierSnapshotService:
    """Moves primary storage tier snapshots through their life cycle and keeps a journal of what it did."""

    store: PrimaryStorageTierSnapshotStore
    validator: PrimaryStorageTierSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryStorageTierSnapshotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary storage tier snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryStorageTierSnapshotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_storage_tier_snapshot_service(
    store: PrimaryStorageTierSnapshotStore,
    clock: Clock,
) -> PrimaryStorageTierSnapshotService:
    return PrimaryStorageTierSnapshotService(
        store=store,
        validator=default_primary_storage_tier_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def primary_storage_tier_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_storage_tier_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def summarize_primary_idle_cluster_reservations_for_snapshot(
    items: list[PrimaryIdleClusterReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_primary_storage_tier_snapshots_from_reservation(
    items: list[PrimaryIdleClusterReservation],
) -> list[PrimaryStorageTierSnapshot]:
    out: list[PrimaryStorageTierSnapshot] = []
    for item in items:
        derived = new_primary_storage_tier_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_primary_storage_tier_snapshot(item: PrimaryStorageTierSnapshot) -> str:
    return normalize_primary_idle_cluster_reservation_code(item.code)
