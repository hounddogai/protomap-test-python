"""Idle cluster adjustments: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.assignment.idle_cluster_assignment import (
    classify_idle_cluster_assignment,
)
from acme_data.domains.costops.idle_cluster.assignment.scheduled_idle_cluster_quota import ScheduledIdleClusterQuota
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterAdjustmentStatus(StrEnum):
    """Where a idle cluster adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IdleClusterAdjustment:
    """A idle cluster adjustment. Its code is unique within a tenant."""

    code: str
    label: str
    source: str
    version: int
    job_id: str
    approved: bool
    dataset_id: str
    timezone: str
    owner_team: str
    null_ratio: float
    status: IdleClusterAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterAdjustmentStatus) -> bool:
        match self.status:
            case IdleClusterAdjustmentStatus.NEW:
                match next_:
                    case IdleClusterAdjustmentStatus.QUEUED:
                        return True
                return False
            case IdleClusterAdjustmentStatus.QUEUED:
                return next_ == IdleClusterAdjustmentStatus.RUNNING or next_ == IdleClusterAdjustmentStatus.DONE
            case IdleClusterAdjustmentStatus.RUNNING:
                return next_ == IdleClusterAdjustmentStatus.FAILED
            case IdleClusterAdjustmentStatus.DONE:
                return next_ == IdleClusterAdjustmentStatus.FAILED
        return False

    def move_to(self, next_: IdleClusterAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'idle cluster adjustment'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.version) * self.null_ratio, 2)

    def copy(self) -> IdleClusterAdjustment:
        return IdleClusterAdjustment(
            code=self.code,
            label=self.label,
            source=self.source,
            version=self.version,
            job_id=self.job_id,
            approved=self.approved,
            dataset_id=self.dataset_id,
            timezone=self.timezone,
            owner_team=self.owner_team,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_idle_cluster_adjustment(code: str, label: str) -> IdleClusterAdjustment:
    """Starts a idle cluster adjustment in status new."""
    return IdleClusterAdjustment(
        code=code,
        label=label,
        source="",
        version=0,
        job_id="",
        approved=False,
        dataset_id="",
        timezone="",
        owner_team="",
        null_ratio=0.0,
        status=IdleClusterAdjustmentStatus.NEW,
    )


class IdleClusterAdjustmentStore(Protocol):
    """Keeps idle cluster adjustments by code."""

    def find(self, code: str) -> IdleClusterAdjustment | None: ...

    def save(self, item: IdleClusterAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterAdjustment]: ...


@dataclass
class MemoryIdleClusterAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterAdjustment]
    order: list[str]

    def find(self, code: str) -> IdleClusterAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterAdjustment) -> None:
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

    def list(self) -> list[IdleClusterAdjustment]:
        out: list[IdleClusterAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_adjustment_store() -> IdleClusterAdjustmentStore:
    return MemoryIdleClusterAdjustmentStore(items={}, order=[])


@dataclass
class CachedIdleClusterAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterAdjustmentStore
    entries: dict[str, IdleClusterAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterAdjustment]:
        return self.inner.list()


def new_cached_idle_cluster_adjustment_store(
    inner: MemoryIdleClusterAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterAdjustmentStore:
    return CachedIdleClusterAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterAdjustmentQuery:
    """Selects idle cluster adjustments. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterAdjustment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterAdjustment]) -> list[IdleClusterAdjustment]:
        matched: list[IdleClusterAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_adjustments(
    store: IdleClusterAdjustmentStore,
    query: IdleClusterAdjustmentQuery,
) -> list[IdleClusterAdjustment]:
    return query.apply(store.list())


@dataclass
class IdleClusterAdjustmentView:
    """How screens and exports show a idle cluster adjustment."""

    code: str
    label: str
    source: str
    version: str
    job_id: str
    approved: str
    dataset_id: str
    timezone: str
    owner_team_text: str
    null_ratio: str
    status_label: str


def to_idle_cluster_adjustment_view(item: IdleClusterAdjustment) -> IdleClusterAdjustmentView:
    return IdleClusterAdjustmentView(
        code=item.code,
        label=truncate(item.label, 40),
        source=item.source,
        version=str(item.version),
        job_id=item.job_id,
        approved=f"{item.approved}",
        dataset_id=truncate(item.dataset_id, 40),
        timezone=item.timezone,
        owner_team_text=truncate(item.owner_team, 40),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_adjustment_views(items: list[IdleClusterAdjustment]) -> list[IdleClusterAdjustmentView]:
    views: list[IdleClusterAdjustmentView] = []
    for item in items:
        views.append(to_idle_cluster_adjustment_view(item))
    return views


def sum_idle_cluster_adjustment_view(view: IdleClusterAdjustmentView) -> float:
    parsed_version = int(view.version)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_version) + parsed_null_ratio


@dataclass
class IdleClusterAdjustmentReport:
    """Totals of idle cluster adjustments by source."""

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


def build_idle_cluster_adjustment_report(
    title: str,
    items: list[IdleClusterAdjustment],
    clock: Clock,
) -> IdleClusterAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_idle_cluster_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_idle_cluster_adjustment(score: float) -> str:
    """Names the band a idle cluster adjustment score falls in."""
    if score < 20.9:
        return "low"
    if score < 29.5:
        return "elevated"
    if score < 66.3:
        return "medium"
    return "watch"


def idle_cluster_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_scheduled_idle_cluster_quotas_for_adjustment(
    items: list[ScheduledIdleClusterQuota],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_idle_cluster_adjustments_from_quota(
    items: list[ScheduledIdleClusterQuota],
) -> list[IdleClusterAdjustment]:
    out: list[IdleClusterAdjustment] = []
    for item in items:
        derived = new_idle_cluster_adjustment(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_idle_cluster_adjustment(item: IdleClusterAdjustment) -> str:
    return classify_idle_cluster_assignment(item.net_load())
