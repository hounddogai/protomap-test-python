"""Global schedule snapshots: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_allocation.export_reservation import (
    ExportReservation,
    export_reservation_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalScheduleSnapshotStatus(StrEnum):
    """Where a global schedule snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalScheduleSnapshot:
    """A global schedule snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    margin: float
    threshold: float
    quantity: int
    budget: float
    status: GlobalScheduleSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalScheduleSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalScheduleSnapshotStatus) -> bool:
        match self.status:
            case GlobalScheduleSnapshotStatus.NEW:
                return next_ == GlobalScheduleSnapshotStatus.RUNNING
            case GlobalScheduleSnapshotStatus.QUEUED:
                return next_ == GlobalScheduleSnapshotStatus.RUNNING
            case GlobalScheduleSnapshotStatus.RUNNING:
                match next_:
                    case GlobalScheduleSnapshotStatus.DONE | GlobalScheduleSnapshotStatus.FAILED:
                        return True
                return False
            case GlobalScheduleSnapshotStatus.DONE:
                return next_ == GlobalScheduleSnapshotStatus.FAILED
        return False

    def move_to(self, next_: GlobalScheduleSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schedule snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.quantity) - self.maximum, 2)

    def copy(self) -> GlobalScheduleSnapshot:
        return GlobalScheduleSnapshot(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            margin=self.margin,
            threshold=self.threshold,
            quantity=self.quantity,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_schedule_snapshot(code: str, title: str) -> GlobalScheduleSnapshot:
    """Starts a global schedule snapshot in status new."""
    return GlobalScheduleSnapshot(
        code=code,
        title=title,
        maximum=0.0,
        margin=0.0,
        threshold=0.0,
        quantity=0,
        budget=0.0,
        status=GlobalScheduleSnapshotStatus.NEW,
    )


class GlobalScheduleSnapshotRule(Protocol):
    """A rule a global schedule snapshot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalScheduleSnapshot) -> list[str]: ...


@dataclass
class GlobalScheduleSnapshotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalScheduleSnapshot) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class GlobalScheduleSnapshotMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalScheduleSnapshot) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class GlobalScheduleSnapshotThresholdRangeRule:
    min: float
    max: float

    def check(self, item: GlobalScheduleSnapshot) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalScheduleSnapshotValidator:
    """Runs every rule of a global schedule snapshot."""

    rules: list[GlobalScheduleSnapshotRule]

    def validate(self, item: GlobalScheduleSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalScheduleSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalScheduleSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_schedule_snapshot_validator() -> GlobalScheduleSnapshotValidator:
    return GlobalScheduleSnapshotValidator(
        rules=[GlobalScheduleSnapshotQuantityRangeRule(min=1000, max=3600), GlobalScheduleSnapshotMaximumRangeRule(min=5.6, max=2758.8), GlobalScheduleSnapshotThresholdRangeRule(min=8.3, max=3372.4)],
    )


class GlobalScheduleSnapshotStore(Protocol):
    """Keeps global schedule snapshots by code."""

    def find(self, code: str) -> GlobalScheduleSnapshot | None: ...

    def save(self, item: GlobalScheduleSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalScheduleSnapshot]: ...


@dataclass
class MemoryGlobalScheduleSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalScheduleSnapshot]
    order: list[str]

    def find(self, code: str) -> GlobalScheduleSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalScheduleSnapshot) -> None:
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

    def list(self) -> list[GlobalScheduleSnapshot]:
        out: list[GlobalScheduleSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schedule_snapshot_store() -> GlobalScheduleSnapshotStore:
    return MemoryGlobalScheduleSnapshotStore(items={}, order=[])


@dataclass
class CachedGlobalScheduleSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalScheduleSnapshotStore
    entries: dict[str, GlobalScheduleSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalScheduleSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalScheduleSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalScheduleSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalScheduleSnapshot]:
        return self.inner.list()


def new_cached_global_schedule_snapshot_store(
    inner: MemoryGlobalScheduleSnapshotStore,
    ttl: int,
    clock: Clock,
) -> GlobalScheduleSnapshotStore:
    return CachedGlobalScheduleSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalScheduleSnapshotQuery:
    """Selects global schedule snapshots. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalScheduleSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalScheduleSnapshot]) -> list[GlobalScheduleSnapshot]:
        matched: list[GlobalScheduleSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schedule_snapshots(
    store: GlobalScheduleSnapshotStore,
    query: GlobalScheduleSnapshotQuery,
) -> list[GlobalScheduleSnapshot]:
    return query.apply(store.list())


@dataclass
class GlobalScheduleSnapshotView:
    """How screens and exports show a global schedule snapshot."""

    code: str
    title: str
    maximum: str
    margin: str
    threshold: str
    quantity: str
    budget: str
    status_label: str


def to_global_schedule_snapshot_view(item: GlobalScheduleSnapshot) -> GlobalScheduleSnapshotView:
    return GlobalScheduleSnapshotView(
        code=truncate(item.code, 64),
        title=item.title,
        maximum=format(item.maximum, ".2f"),
        margin=format(item.margin, ".2f"),
        threshold=format(item.threshold, ".2f"),
        quantity=str(item.quantity),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_schedule_snapshot_views(items: list[GlobalScheduleSnapshot]) -> list[GlobalScheduleSnapshotView]:
    views: list[GlobalScheduleSnapshotView] = []
    for item in items:
        views.append(to_global_schedule_snapshot_view(item))
    return views


def sum_global_schedule_snapshot_view(view: GlobalScheduleSnapshotView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_margin = float(view.margin)
    parsed_threshold = float(view.threshold)
    return parsed_maximum + parsed_margin + parsed_threshold


@dataclass
class GlobalScheduleSnapshotReport:
    """Totals of global schedule snapshots by title."""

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


def build_global_schedule_snapshot_report(
    title: str,
    items: list[GlobalScheduleSnapshot],
    clock: Clock,
) -> GlobalScheduleSnapshotReport:
    groups: dict[str, list[GlobalScheduleSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalScheduleSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return GlobalScheduleSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_global_schedule_snapshot(score: float) -> str:
    """Names the band a global schedule snapshot score falls in."""
    if score < 32.1:
        return "minimal"
    if score < 39.2:
        return "ok"
    if score < 53.4:
        return "elevated"
    return "critical"


def global_schedule_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_export_reservations_for_snapshot(items: list[ExportReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_global_schedule_snapshots_from_reservation(
    items: list[ExportReservation],
) -> list[GlobalScheduleSnapshot]:
    out: list[GlobalScheduleSnapshot] = []
    for item in items:
        derived = new_global_schedule_snapshot(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_global_schedule_snapshot(item: GlobalScheduleSnapshot) -> float:
    return export_reservation_weight(7, True)
