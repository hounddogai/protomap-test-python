"""Seasonal cell run thresholds: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalCellRunThresholdStatus(StrEnum):
    """Where a seasonal cell run threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalCellRunThreshold:
    """The record of a seasonal cell run threshold and its current status."""

    code: str
    title: str
    summary: str
    ends_at: int
    segment: str
    version: int
    owner_id: str
    status: SeasonalCellRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCellRunThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCellRunThresholdStatus) -> bool:
        match self.status:
            case SeasonalCellRunThresholdStatus.NEW:
                return next_ == SeasonalCellRunThresholdStatus.RUNNING or next_ == SeasonalCellRunThresholdStatus.FAILED
            case SeasonalCellRunThresholdStatus.QUEUED:
                match next_:
                    case SeasonalCellRunThresholdStatus.RUNNING | SeasonalCellRunThresholdStatus.DONE:
                        return True
                return False
            case SeasonalCellRunThresholdStatus.RUNNING:
                match next_:
                    case SeasonalCellRunThresholdStatus.DONE | SeasonalCellRunThresholdStatus.FAILED:
                        return True
                return False
            case SeasonalCellRunThresholdStatus.DONE:
                return next_ == SeasonalCellRunThresholdStatus.FAILED
        return False

    def move_to(self, next_: SeasonalCellRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cell run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'seasonal cell run threshold'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.version) + float(self.ends_at), 2)

    def copy(self) -> SeasonalCellRunThreshold:
        return SeasonalCellRunThreshold(
            code=self.code,
            title=self.title,
            summary=self.summary,
            ends_at=self.ends_at,
            segment=self.segment,
            version=self.version,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_seasonal_cell_run_threshold(code: str, title: str) -> SeasonalCellRunThreshold:
    """Starts a seasonal cell run threshold in status new."""
    return SeasonalCellRunThreshold(
        code=code,
        title=title,
        summary="",
        ends_at=0,
        segment="",
        version=0,
        owner_id="",
        status=SeasonalCellRunThresholdStatus.NEW,
    )


class SeasonalCellRunThresholdStore(Protocol):
    """Keeps seasonal cell run thresholds by code."""

    def find(self, code: str) -> SeasonalCellRunThreshold | None: ...

    def save(self, item: SeasonalCellRunThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCellRunThreshold]: ...


@dataclass
class MemorySeasonalCellRunThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCellRunThreshold]
    order: list[str]

    def find(self, code: str) -> SeasonalCellRunThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCellRunThreshold) -> None:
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

    def list(self) -> list[SeasonalCellRunThreshold]:
        out: list[SeasonalCellRunThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cell_run_threshold_store() -> SeasonalCellRunThresholdStore:
    return MemorySeasonalCellRunThresholdStore(items={}, order=[])


@dataclass
class CachedSeasonalCellRunThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCellRunThresholdStore
    entries: dict[str, SeasonalCellRunThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCellRunThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCellRunThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCellRunThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCellRunThreshold]:
        return self.inner.list()


def new_cached_seasonal_cell_run_threshold_store(
    inner: MemorySeasonalCellRunThresholdStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCellRunThresholdStore:
    return CachedSeasonalCellRunThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCellRunThresholdQuery:
    """Selects seasonal cell run thresholds. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCellRunThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCellRunThreshold]) -> list[SeasonalCellRunThreshold]:
        matched: list[SeasonalCellRunThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cell_run_thresholds(
    store: SeasonalCellRunThresholdStore,
    query: SeasonalCellRunThresholdQuery,
) -> list[SeasonalCellRunThreshold]:
    return query.apply(store.list())


@dataclass
class SeasonalCellRunThresholdReport:
    """Totals of seasonal cell run thresholds by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_seasonal_cell_run_threshold_report(
    title: str,
    items: list[SeasonalCellRunThreshold],
    clock: Clock,
) -> SeasonalCellRunThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalCellRunThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_cell_run_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def seasonal_cell_run_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def seasonal_cell_run_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_cell_run_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51504.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51504.0:
            break
        spent += amount
        accepted += 1
    return accepted
