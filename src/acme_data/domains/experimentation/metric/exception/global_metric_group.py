"""Global metric groups: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalMetricGroupStatus(StrEnum):
    """Where a global metric group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalMetricGroup:
    """One global metric group, with what the planners need to act on it."""

    code: str
    label: str
    owner_team: str
    schema_version: int
    channel: str
    status: GlobalMetricGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMetricGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalMetricGroupStatus) -> bool:
        match self.status:
            case GlobalMetricGroupStatus.CREATED:
                match next_:
                    case GlobalMetricGroupStatus.VALIDATED:
                        return True
                return False
            case GlobalMetricGroupStatus.VALIDATED:
                return next_ == GlobalMetricGroupStatus.PUBLISHED or next_ == GlobalMetricGroupStatus.RETIRED
            case GlobalMetricGroupStatus.PUBLISHED:
                return next_ == GlobalMetricGroupStatus.RETIRED
        return False

    def move_to(self, next_: GlobalMetricGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global metric group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> GlobalMetricGroup:
        return GlobalMetricGroup(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            schema_version=self.schema_version,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_metric_group(code: str, label: str) -> GlobalMetricGroup:
    """Starts a global metric group in status created."""
    return GlobalMetricGroup(
        code=code,
        label=label,
        owner_team="",
        schema_version=0,
        channel="",
        status=GlobalMetricGroupStatus.CREATED,
    )


class GlobalMetricGroupStore(Protocol):
    """Keeps global metric groups by code."""

    def find(self, code: str) -> GlobalMetricGroup | None: ...

    def save(self, item: GlobalMetricGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMetricGroup]: ...


@dataclass
class MemoryGlobalMetricGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMetricGroup]
    order: list[str]

    def find(self, code: str) -> GlobalMetricGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMetricGroup) -> None:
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

    def list(self) -> list[GlobalMetricGroup]:
        out: list[GlobalMetricGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_metric_group_store() -> GlobalMetricGroupStore:
    return MemoryGlobalMetricGroupStore(items={}, order=[])


@dataclass
class CachedGlobalMetricGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMetricGroupStore
    entries: dict[str, GlobalMetricGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMetricGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMetricGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMetricGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMetricGroup]:
        return self.inner.list()


def new_cached_global_metric_group_store(
    inner: MemoryGlobalMetricGroupStore,
    ttl: int,
    clock: Clock,
) -> GlobalMetricGroupStore:
    return CachedGlobalMetricGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalMetricGroupQuery:
    """Selects global metric groups. Empty fields match all."""

    owner_team: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMetricGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMetricGroup]) -> list[GlobalMetricGroup]:
        matched: list[GlobalMetricGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_metric_groups(
    store: GlobalMetricGroupStore,
    query: GlobalMetricGroupQuery,
) -> list[GlobalMetricGroup]:
    return query.apply(store.list())


@dataclass
class GlobalMetricGroupReport:
    """Totals of global metric groups by owner team."""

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


def build_global_metric_group_report(
    title: str,
    items: list[GlobalMetricGroup],
    clock: Clock,
) -> GlobalMetricGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalMetricGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_metric_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def global_metric_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_metric_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-metric-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
