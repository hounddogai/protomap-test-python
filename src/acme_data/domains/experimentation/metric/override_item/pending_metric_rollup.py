"""Pending metric rollups: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingMetricRollupStatus(StrEnum):
    """Where a pending metric rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingMetricRollup:
    """A pending metric rollup. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    grace_days: int
    owner_team: str
    unit: str
    status: PendingMetricRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMetricRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingMetricRollupStatus) -> bool:
        match self.status:
            case PendingMetricRollupStatus.IDLE:
                match next_:
                    case PendingMetricRollupStatus.READY:
                        return True
                return False
            case PendingMetricRollupStatus.WARMING:
                match next_:
                    case PendingMetricRollupStatus.STOPPED:
                        return True
                return False
            case PendingMetricRollupStatus.READY:
                return next_ == PendingMetricRollupStatus.DRAINING or next_ == PendingMetricRollupStatus.STOPPED
            case PendingMetricRollupStatus.DRAINING:
                return next_ == PendingMetricRollupStatus.STOPPED
        return False

    def move_to(self, next_: PendingMetricRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending metric rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> PendingMetricRollup:
        return PendingMetricRollup(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            grace_days=self.grace_days,
            owner_team=self.owner_team,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_metric_rollup(code: str, title: str) -> PendingMetricRollup:
    """Starts a pending metric rollup in status idle."""
    return PendingMetricRollup(
        code=code,
        title=title,
        job_id="",
        grace_days=0,
        owner_team="",
        unit="",
        status=PendingMetricRollupStatus.IDLE,
    )


class PendingMetricRollupStore(Protocol):
    """Keeps pending metric rollups by code."""

    def find(self, code: str) -> PendingMetricRollup | None: ...

    def save(self, item: PendingMetricRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMetricRollup]: ...


@dataclass
class MemoryPendingMetricRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMetricRollup]
    order: list[str]

    def find(self, code: str) -> PendingMetricRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMetricRollup) -> None:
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

    def list(self) -> list[PendingMetricRollup]:
        out: list[PendingMetricRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_metric_rollup_store() -> PendingMetricRollupStore:
    return MemoryPendingMetricRollupStore(items={}, order=[])


@dataclass
class CachedPendingMetricRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMetricRollupStore
    entries: dict[str, PendingMetricRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMetricRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMetricRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMetricRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMetricRollup]:
        return self.inner.list()


def new_cached_pending_metric_rollup_store(
    inner: MemoryPendingMetricRollupStore,
    ttl: int,
    clock: Clock,
) -> PendingMetricRollupStore:
    return CachedPendingMetricRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMetricRollupQuery:
    """Selects pending metric rollups. Empty fields match all."""

    owner_team: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMetricRollup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMetricRollup]) -> list[PendingMetricRollup]:
        matched: list[PendingMetricRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_metric_rollups(
    store: PendingMetricRollupStore,
    query: PendingMetricRollupQuery,
) -> list[PendingMetricRollup]:
    return query.apply(store.list())


@dataclass
class PendingMetricRollupView:
    """How screens and exports show a pending metric rollup."""

    code_text: str
    title: str
    job_id: str
    grace_days: str
    owner_team: str
    unit: str
    status_label: str


def to_pending_metric_rollup_view(item: PendingMetricRollup) -> PendingMetricRollupView:
    return PendingMetricRollupView(
        code_text=item.code,
        title=truncate(item.title, 64),
        job_id=item.job_id,
        grace_days=str(item.grace_days),
        owner_team=item.owner_team,
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_pending_metric_rollup_views(items: list[PendingMetricRollup]) -> list[PendingMetricRollupView]:
    views: list[PendingMetricRollupView] = []
    for item in items:
        views.append(to_pending_metric_rollup_view(item))
    return views


def sum_pending_metric_rollup_view(view: PendingMetricRollupView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class PendingMetricRollupReport:
    """Totals of pending metric rollups by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_pending_metric_rollup_report(
    title: str,
    items: list[PendingMetricRollup],
    clock: Clock,
) -> PendingMetricRollupReport:
    groups: dict[str, list[PendingMetricRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingMetricRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingMetricRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_metric_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-metric-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_metric_rollup_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_pending_metric_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
