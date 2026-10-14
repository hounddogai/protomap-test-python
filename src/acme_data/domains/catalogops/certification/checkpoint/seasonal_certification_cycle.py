"""Seasonal certification cycles: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalCertificationCycleStatus(StrEnum):
    """Where a seasonal certification cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalCertificationCycle:
    """A seasonal certification cycle. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    dataset_id: str
    rate: float
    attempts: int
    feature_name: str
    status: SeasonalCertificationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCertificationCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCertificationCycleStatus) -> bool:
        match self.status:
            case SeasonalCertificationCycleStatus.NEW:
                match next_:
                    case SeasonalCertificationCycleStatus.FAILED:
                        return True
                return False
            case SeasonalCertificationCycleStatus.QUEUED:
                return next_ == SeasonalCertificationCycleStatus.DONE or next_ == SeasonalCertificationCycleStatus.FAILED
            case SeasonalCertificationCycleStatus.RUNNING:
                match next_:
                    case SeasonalCertificationCycleStatus.DONE | SeasonalCertificationCycleStatus.FAILED:
                        return True
                return False
            case SeasonalCertificationCycleStatus.DONE:
                return next_ == SeasonalCertificationCycleStatus.FAILED
        return False

    def move_to(self, next_: SeasonalCertificationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal certification cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(self.rate + float(self.attempts), 2)

    def copy(self) -> SeasonalCertificationCycle:
        return SeasonalCertificationCycle(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            dataset_id=self.dataset_id,
            rate=self.rate,
            attempts=self.attempts,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_certification_cycle(code: str, title: str) -> SeasonalCertificationCycle:
    """Starts a seasonal certification cycle in status new."""
    return SeasonalCertificationCycle(
        code=code,
        title=title,
        job_id="",
        dataset_id="",
        rate=0.0,
        attempts=0,
        feature_name="",
        status=SeasonalCertificationCycleStatus.NEW,
    )


class SeasonalCertificationCycleStore(Protocol):
    """Keeps seasonal certification cycles by code."""

    def find(self, code: str) -> SeasonalCertificationCycle | None: ...

    def save(self, item: SeasonalCertificationCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCertificationCycle]: ...


@dataclass
class MemorySeasonalCertificationCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCertificationCycle]
    order: list[str]

    def find(self, code: str) -> SeasonalCertificationCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCertificationCycle) -> None:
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

    def list(self) -> list[SeasonalCertificationCycle]:
        out: list[SeasonalCertificationCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_certification_cycle_store() -> SeasonalCertificationCycleStore:
    return MemorySeasonalCertificationCycleStore(items={}, order=[])


@dataclass
class CachedSeasonalCertificationCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCertificationCycleStore
    entries: dict[str, SeasonalCertificationCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCertificationCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCertificationCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCertificationCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCertificationCycle]:
        return self.inner.list()


def new_cached_seasonal_certification_cycle_store(
    inner: MemorySeasonalCertificationCycleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCertificationCycleStore:
    return CachedSeasonalCertificationCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCertificationCycleQuery:
    """Selects seasonal certification cycles. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCertificationCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCertificationCycle]) -> list[SeasonalCertificationCycle]:
        matched: list[SeasonalCertificationCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_certification_cycles(
    store: SeasonalCertificationCycleStore,
    query: SeasonalCertificationCycleQuery,
) -> list[SeasonalCertificationCycle]:
    return query.apply(store.list())


@dataclass
class SeasonalCertificationCycleView:
    """How screens and exports show a seasonal certification cycle."""

    code: str
    title: str
    job_id: str
    dataset_id: str
    rate: str
    attempts: str
    feature_name: str
    status_label: str


def to_seasonal_certification_cycle_view(item: SeasonalCertificationCycle) -> SeasonalCertificationCycleView:
    return SeasonalCertificationCycleView(
        code=item.code,
        title=truncate(item.title, 120),
        job_id=truncate(item.job_id, 120),
        dataset_id=item.dataset_id,
        rate=format(item.rate, ".2f"),
        attempts=str(item.attempts),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_certification_cycle_views(
    items: list[SeasonalCertificationCycle],
) -> list[SeasonalCertificationCycleView]:
    views: list[SeasonalCertificationCycleView] = []
    for item in items:
        views.append(to_seasonal_certification_cycle_view(item))
    return views


def sum_seasonal_certification_cycle_view(view: SeasonalCertificationCycleView) -> float:
    parsed_rate = float(view.rate)
    parsed_attempts = int(view.attempts)
    return parsed_rate + float(parsed_attempts)


@dataclass
class SeasonalCertificationCycleReport:
    """Totals of seasonal certification cycles by title."""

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


def build_seasonal_certification_cycle_report(
    title: str,
    items: list[SeasonalCertificationCycle],
    clock: Clock,
) -> SeasonalCertificationCycleReport:
    groups: dict[str, list[SeasonalCertificationCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalCertificationCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return SeasonalCertificationCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_certification_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_certification_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-certification-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
