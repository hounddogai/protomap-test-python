"""Strict cursor variances: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictCursorVarianceStatus(StrEnum):
    """Where a strict cursor variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictCursorVariance:
    """A strict cursor variance as the cursor team keeps it."""

    code: str
    label: str
    country: str
    window_days: int
    external_ref: str
    checksum: str
    segment: str
    capacity: int
    score: float
    null_ratio: float
    accuracy: float
    status: StrictCursorVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCursorVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictCursorVarianceStatus) -> bool:
        match self.status:
            case StrictCursorVarianceStatus.NEW:
                return next_ == StrictCursorVarianceStatus.RUNNING
            case StrictCursorVarianceStatus.QUEUED:
                return next_ == StrictCursorVarianceStatus.RUNNING
            case StrictCursorVarianceStatus.RUNNING:
                match next_:
                    case StrictCursorVarianceStatus.FAILED:
                        return True
                return False
            case StrictCursorVarianceStatus.DONE:
                match next_:
                    case StrictCursorVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCursorVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cursor variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_volume(self) -> float:
        return round(float(self.capacity) * self.null_ratio, 2)

    def copy(self) -> StrictCursorVariance:
        return StrictCursorVariance(
            code=self.code,
            label=self.label,
            country=self.country,
            window_days=self.window_days,
            external_ref=self.external_ref,
            checksum=self.checksum,
            segment=self.segment,
            capacity=self.capacity,
            score=self.score,
            null_ratio=self.null_ratio,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_cursor_variance(code: str, label: str) -> StrictCursorVariance:
    """Starts a strict cursor variance in status new."""
    return StrictCursorVariance(
        code=code,
        label=label,
        country="",
        window_days=0,
        external_ref="",
        checksum="",
        segment="",
        capacity=0,
        score=0.0,
        null_ratio=0.0,
        accuracy=0.0,
        status=StrictCursorVarianceStatus.NEW,
    )


class StrictCursorVarianceStore(Protocol):
    """Keeps strict cursor variances by code."""

    def find(self, code: str) -> StrictCursorVariance | None: ...

    def save(self, item: StrictCursorVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCursorVariance]: ...


@dataclass
class MemoryStrictCursorVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCursorVariance]
    order: list[str]

    def find(self, code: str) -> StrictCursorVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCursorVariance) -> None:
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

    def list(self) -> list[StrictCursorVariance]:
        out: list[StrictCursorVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cursor_variance_store() -> StrictCursorVarianceStore:
    return MemoryStrictCursorVarianceStore(items={}, order=[])


@dataclass
class CachedStrictCursorVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCursorVarianceStore
    entries: dict[str, StrictCursorVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCursorVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCursorVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCursorVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCursorVariance]:
        return self.inner.list()


def new_cached_strict_cursor_variance_store(
    inner: MemoryStrictCursorVarianceStore,
    ttl: int,
    clock: Clock,
) -> StrictCursorVarianceStore:
    return CachedStrictCursorVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCursorVarianceQuery:
    """Selects strict cursor variances. Empty fields match all."""

    country: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCursorVariance) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCursorVariance]) -> list[StrictCursorVariance]:
        matched: list[StrictCursorVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cursor_variances(
    store: StrictCursorVarianceStore,
    query: StrictCursorVarianceQuery,
) -> list[StrictCursorVariance]:
    return query.apply(store.list())


@dataclass
class StrictCursorVarianceReport:
    """Totals of strict cursor variances by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_strict_cursor_variance_report(
    title: str,
    items: list[StrictCursorVariance],
    clock: Clock,
) -> StrictCursorVarianceReport:
    groups: dict[str, list[StrictCursorVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictCursorVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return StrictCursorVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_cursor_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_strict_cursor_variance_code(code: str) -> str:
    """Puts a strict cursor variance code in its canonical SCV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCV-"):
        return clean
    return f"SCV-{clean.replace(' ', '-')}"


def strict_cursor_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
