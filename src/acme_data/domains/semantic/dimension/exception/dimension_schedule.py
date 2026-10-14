"""Dimension schedules: the record, its stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DimensionScheduleStatus(StrEnum):
    """Where a dimension schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DimensionSchedule:
    """A dimension schedule. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    floor_value: float
    rate: float
    drift: float
    attributes: dict[str, str]
    limit: int
    status: DimensionScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionScheduleStatus) -> bool:
        match self.status:
            case DimensionScheduleStatus.REQUESTED:
                match next_:
                    case DimensionScheduleStatus.GRANTED:
                        return True
                return False
            case DimensionScheduleStatus.GRANTED:
                match next_:
                    case DimensionScheduleStatus.REVOKED | DimensionScheduleStatus.EXPIRED:
                        return True
                return False
            case DimensionScheduleStatus.REVOKED:
                match next_:
                    case DimensionScheduleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(float(self.limit) - self.rate, 2)

    def copy(self) -> DimensionSchedule:
        return DimensionSchedule(
            code=self.code,
            name=self.name,
            approved=self.approved,
            floor_value=self.floor_value,
            rate=self.rate,
            drift=self.drift,
            attributes=self.attributes,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dimension_schedule(code: str, name: str) -> DimensionSchedule:
    """Starts a dimension schedule in status requested."""
    return DimensionSchedule(
        code=code,
        name=name,
        approved=False,
        floor_value=0.0,
        rate=0.0,
        drift=0.0,
        attributes={},
        limit=0,
        status=DimensionScheduleStatus.REQUESTED,
    )


class DimensionScheduleStore(Protocol):
    """Keeps dimension schedules by code."""

    def find(self, code: str) -> DimensionSchedule | None: ...

    def save(self, item: DimensionSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionSchedule]: ...


@dataclass
class MemoryDimensionScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionSchedule]
    order: list[str]

    def find(self, code: str) -> DimensionSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionSchedule) -> None:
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

    def list(self) -> list[DimensionSchedule]:
        out: list[DimensionSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_schedule_store() -> DimensionScheduleStore:
    return MemoryDimensionScheduleStore(items={}, order=[])


@dataclass
class CachedDimensionScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionScheduleStore
    entries: dict[str, DimensionSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionSchedule]:
        return self.inner.list()


def new_cached_dimension_schedule_store(
    inner: MemoryDimensionScheduleStore,
    ttl: int,
    clock: Clock,
) -> DimensionScheduleStore:
    return CachedDimensionScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionScheduleQuery:
    """Selects dimension schedules. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionSchedule]) -> list[DimensionSchedule]:
        matched: list[DimensionSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_schedules(
    store: DimensionScheduleStore,
    query: DimensionScheduleQuery,
) -> list[DimensionSchedule]:
    return query.apply(store.list())


@dataclass
class DimensionScheduleReport:
    """Totals of dimension schedules by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_dimension_schedule_report(
    title: str,
    items: list[DimensionSchedule],
    clock: Clock,
) -> DimensionScheduleReport:
    groups: dict[str, list[DimensionSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return DimensionScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dimension_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_dimension_schedule_code(code: str) -> str:
    """Puts a dimension schedule code in its canonical DS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DS-"):
        return clean
    return f"DS-{clean.replace(' ', '-')}"


def probe_dimension_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
