"""Exposure baselines: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureBaselineStatus(StrEnum):
    """Where a exposure baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureBaseline:
    """A exposure baseline. Its code is unique within a tenant."""

    code: str
    name: str
    label: str
    job_id: str
    attempts: int
    amount: float
    score: float
    budget: float
    duration_minutes: int
    threshold: float
    locale: str
    status: ExposureBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureBaselineStatus) -> bool:
        match self.status:
            case ExposureBaselineStatus.NEW:
                return next_ == ExposureBaselineStatus.DONE or next_ == ExposureBaselineStatus.FAILED
            case ExposureBaselineStatus.QUEUED:
                match next_:
                    case ExposureBaselineStatus.RUNNING:
                        return True
                return False
            case ExposureBaselineStatus.RUNNING:
                return next_ == ExposureBaselineStatus.FAILED
            case ExposureBaselineStatus.DONE:
                return next_ == ExposureBaselineStatus.FAILED
        return False

    def move_to(self, next_: ExposureBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'exposure baseline'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.score * self.amount, 2)

    def copy(self) -> ExposureBaseline:
        return ExposureBaseline(
            code=self.code,
            name=self.name,
            label=self.label,
            job_id=self.job_id,
            attempts=self.attempts,
            amount=self.amount,
            score=self.score,
            budget=self.budget,
            duration_minutes=self.duration_minutes,
            threshold=self.threshold,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_exposure_baseline(code: str, name: str) -> ExposureBaseline:
    """Starts a exposure baseline in status new."""
    return ExposureBaseline(
        code=code,
        name=name,
        label="",
        job_id="",
        attempts=0,
        amount=0.0,
        score=0.0,
        budget=0.0,
        duration_minutes=0,
        threshold=0.0,
        locale="",
        status=ExposureBaselineStatus.NEW,
    )


class ExposureBaselineStore(Protocol):
    """Keeps exposure baselines by code."""

    def find(self, code: str) -> ExposureBaseline | None: ...

    def save(self, item: ExposureBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureBaseline]: ...


@dataclass
class MemoryExposureBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureBaseline]
    order: list[str]

    def find(self, code: str) -> ExposureBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureBaseline) -> None:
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

    def list(self) -> list[ExposureBaseline]:
        out: list[ExposureBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_baseline_store() -> ExposureBaselineStore:
    return MemoryExposureBaselineStore(items={}, order=[])


@dataclass
class CachedExposureBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureBaselineStore
    entries: dict[str, ExposureBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureBaseline]:
        return self.inner.list()


def new_cached_exposure_baseline_store(
    inner: MemoryExposureBaselineStore,
    ttl: int,
    clock: Clock,
) -> ExposureBaselineStore:
    return CachedExposureBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureBaselineQuery:
    """Selects exposure baselines. Empty fields match all."""

    locale: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureBaseline) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureBaseline]) -> list[ExposureBaseline]:
        matched: list[ExposureBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_baselines(store: ExposureBaselineStore, query: ExposureBaselineQuery) -> list[ExposureBaseline]:
    return query.apply(store.list())


@dataclass
class ExposureBaselineReport:
    """Totals of exposure baselines by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_exposure_baseline_report(
    title: str,
    items: list[ExposureBaseline],
    clock: Clock,
) -> ExposureBaselineReport:
    groups: dict[str, list[ExposureBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ExposureBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_exposure_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def exposure_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_exposure_baseline(score: float) -> str:
    """Names the band a exposure baseline score falls in."""
    if score < 14.1:
        return "high"
    if score < 28.4:
        return "medium"
    if score < 30.4:
        return "ok"
    return "low"
