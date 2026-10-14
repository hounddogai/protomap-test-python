"""View cycles: the record, its stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewCycleStatus(StrEnum):
    """Where a view cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ViewCycle:
    """The record of a view cycle and its current status."""

    code: str
    name: str
    revision: int
    ends_at: int
    region: str
    starts_at: int
    summary: str
    schema_version: int
    floor_value: float
    freshness_hours: int
    status: ViewCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ViewCycleStatus) -> bool:
        match self.status:
            case ViewCycleStatus.REQUESTED:
                match next_:
                    case ViewCycleStatus.EXPIRED:
                        return True
                return False
            case ViewCycleStatus.GRANTED:
                match next_:
                    case ViewCycleStatus.REVOKED | ViewCycleStatus.EXPIRED:
                        return True
                return False
            case ViewCycleStatus.REVOKED:
                return next_ == ViewCycleStatus.EXPIRED
        return False

    def move_to(self, next_: ViewCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.revision) - float(self.schema_version), 2)

    def copy(self) -> ViewCycle:
        return ViewCycle(
            code=self.code,
            name=self.name,
            revision=self.revision,
            ends_at=self.ends_at,
            region=self.region,
            starts_at=self.starts_at,
            summary=self.summary,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_view_cycle(code: str, name: str) -> ViewCycle:
    """Starts a view cycle in status requested."""
    return ViewCycle(
        code=code,
        name=name,
        revision=0,
        ends_at=0,
        region="",
        starts_at=0,
        summary="",
        schema_version=0,
        floor_value=0.0,
        freshness_hours=0,
        status=ViewCycleStatus.REQUESTED,
    )


class ViewCycleStore(Protocol):
    """Keeps view cycles by code."""

    def find(self, code: str) -> ViewCycle | None: ...

    def save(self, item: ViewCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewCycle]: ...


@dataclass
class MemoryViewCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewCycle]
    order: list[str]

    def find(self, code: str) -> ViewCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewCycle) -> None:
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

    def list(self) -> list[ViewCycle]:
        out: list[ViewCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_cycle_store() -> ViewCycleStore:
    return MemoryViewCycleStore(items={}, order=[])


@dataclass
class CachedViewCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewCycleStore
    entries: dict[str, ViewCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewCycle]:
        return self.inner.list()


def new_cached_view_cycle_store(inner: MemoryViewCycleStore, ttl: int, clock: Clock) -> ViewCycleStore:
    return CachedViewCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewCycleQuery:
    """Selects view cycles. Empty fields match all."""

    region: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewCycle) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewCycle]) -> list[ViewCycle]:
        matched: list[ViewCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_cycles(store: ViewCycleStore, query: ViewCycleQuery) -> list[ViewCycle]:
    return query.apply(store.list())


@dataclass
class ViewCycleReport:
    """Totals of view cycles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_view_cycle_report(title: str, items: list[ViewCycle], clock: Clock) -> ViewCycleReport:
    groups: dict[str, list[ViewCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ViewCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_view_cycle(score: float) -> str:
    """Names the band a view cycle score falls in."""
    if score < 51.0:
        return "high"
    if score < 98.6:
        return "minimal"
    if score < 99.7:
        return "low"
    return "ok"


def view_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_view_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_view_cycle_code(code: str) -> str:
    """Puts a view cycle code in its canonical VC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VC-"):
        return clean
    return f"VC-{clean.replace(' ', '-')}"
