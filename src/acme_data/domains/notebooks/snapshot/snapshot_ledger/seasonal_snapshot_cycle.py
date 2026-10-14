"""Seasonal snapshot cycles: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalSnapshotCycleStatus(StrEnum):
    """Where a seasonal snapshot cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalSnapshotCycle:
    """A seasonal snapshot cycle. Its code is unique within a tenant."""

    code: str
    name: str
    row_count: int
    checksum: str
    source: str
    freshness_hours: int
    attributes: dict[str, str]
    active: bool
    status: SeasonalSnapshotCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalSnapshotCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalSnapshotCycleStatus) -> bool:
        match self.status:
            case SeasonalSnapshotCycleStatus.NEW:
                match next_:
                    case SeasonalSnapshotCycleStatus.FAILED:
                        return True
                return False
            case SeasonalSnapshotCycleStatus.QUEUED:
                return next_ == SeasonalSnapshotCycleStatus.DONE
            case SeasonalSnapshotCycleStatus.RUNNING:
                return next_ == SeasonalSnapshotCycleStatus.DONE or next_ == SeasonalSnapshotCycleStatus.FAILED
            case SeasonalSnapshotCycleStatus.DONE:
                return next_ == SeasonalSnapshotCycleStatus.FAILED
        return False

    def move_to(self, next_: SeasonalSnapshotCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal snapshot cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(float(self.row_count) * float(self.freshness_hours), 2)

    def copy(self) -> SeasonalSnapshotCycle:
        return SeasonalSnapshotCycle(
            code=self.code,
            name=self.name,
            row_count=self.row_count,
            checksum=self.checksum,
            source=self.source,
            freshness_hours=self.freshness_hours,
            attributes=self.attributes,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_snapshot_cycle(code: str, name: str) -> SeasonalSnapshotCycle:
    """Starts a seasonal snapshot cycle in status new."""
    return SeasonalSnapshotCycle(
        code=code,
        name=name,
        row_count=0,
        checksum="",
        source="",
        freshness_hours=0,
        attributes={},
        active=False,
        status=SeasonalSnapshotCycleStatus.NEW,
    )


class SeasonalSnapshotCycleStore(Protocol):
    """Keeps seasonal snapshot cycles by code."""

    def find(self, code: str) -> SeasonalSnapshotCycle | None: ...

    def save(self, item: SeasonalSnapshotCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalSnapshotCycle]: ...


@dataclass
class MemorySeasonalSnapshotCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalSnapshotCycle]
    order: list[str]

    def find(self, code: str) -> SeasonalSnapshotCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalSnapshotCycle) -> None:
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

    def list(self) -> list[SeasonalSnapshotCycle]:
        out: list[SeasonalSnapshotCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_snapshot_cycle_store() -> SeasonalSnapshotCycleStore:
    return MemorySeasonalSnapshotCycleStore(items={}, order=[])


@dataclass
class CachedSeasonalSnapshotCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalSnapshotCycleStore
    entries: dict[str, SeasonalSnapshotCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalSnapshotCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalSnapshotCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalSnapshotCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalSnapshotCycle]:
        return self.inner.list()


def new_cached_seasonal_snapshot_cycle_store(
    inner: MemorySeasonalSnapshotCycleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalSnapshotCycleStore:
    return CachedSeasonalSnapshotCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalSnapshotCycleQuery:
    """Selects seasonal snapshot cycles. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalSnapshotCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalSnapshotCycle]) -> list[SeasonalSnapshotCycle]:
        matched: list[SeasonalSnapshotCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_snapshot_cycles(
    store: SeasonalSnapshotCycleStore,
    query: SeasonalSnapshotCycleQuery,
) -> list[SeasonalSnapshotCycle]:
    return query.apply(store.list())


@dataclass
class SeasonalSnapshotCycleView:
    """How screens and exports show a seasonal snapshot cycle."""

    code: str
    name_text: str
    row_count: str
    checksum: str
    source: str
    freshness_hours: str
    active: str
    status_label: str


def to_seasonal_snapshot_cycle_view(item: SeasonalSnapshotCycle) -> SeasonalSnapshotCycleView:
    return SeasonalSnapshotCycleView(
        code=item.code,
        name_text=item.name,
        row_count=str(item.row_count),
        checksum=truncate(item.checksum, 80),
        source=truncate(item.source, 80),
        freshness_hours=str(item.freshness_hours),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_snapshot_cycle_views(items: list[SeasonalSnapshotCycle]) -> list[SeasonalSnapshotCycleView]:
    views: list[SeasonalSnapshotCycleView] = []
    for item in items:
        views.append(to_seasonal_snapshot_cycle_view(item))
    return views


def sum_seasonal_snapshot_cycle_view(view: SeasonalSnapshotCycleView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_row_count) + float(parsed_freshness_hours)


@dataclass
class SeasonalSnapshotCycleReport:
    """Totals of seasonal snapshot cycles by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_seasonal_snapshot_cycle_report(
    title: str,
    items: list[SeasonalSnapshotCycle],
    clock: Clock,
) -> SeasonalSnapshotCycleReport:
    groups: dict[str, list[SeasonalSnapshotCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalSnapshotCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return SeasonalSnapshotCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_snapshot_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_seasonal_snapshot_cycle_code(code: str) -> str:
    """Puts a seasonal snapshot cycle code in its canonical SSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSC-"):
        return clean
    return f"SSC-{clean.replace(' ', '-')}"


def classify_seasonal_snapshot_cycle(score: float) -> str:
    """Names the band a seasonal snapshot cycle score falls in."""
    if score < 25.7:
        return "low"
    if score < 47.4:
        return "high"
    if score < 90.0:
        return "watch"
    return "critical"
