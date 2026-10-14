"""View reservations: the record, its stores, calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.audit.primary_dimension_audit import (
    PrimaryDimensionAudit,
    classify_primary_dimension_audit,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ViewReservationStatus(StrEnum):
    """Where a view reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ViewReservation:
    """One view reservation, with what the planners need to act on it."""

    code: str
    title: str
    country: str
    pinned: bool
    owner_team: str
    schema_version: int
    ends_at: int
    archived: bool
    grace_days: int
    timezone: str
    status: ViewReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ViewReservationStatus) -> bool:
        match self.status:
            case ViewReservationStatus.IDLE:
                match next_:
                    case ViewReservationStatus.DRAINING:
                        return True
                return False
            case ViewReservationStatus.WARMING:
                match next_:
                    case ViewReservationStatus.READY | ViewReservationStatus.DRAINING:
                        return True
                return False
            case ViewReservationStatus.READY:
                match next_:
                    case ViewReservationStatus.DRAINING | ViewReservationStatus.STOPPED:
                        return True
                return False
            case ViewReservationStatus.DRAINING:
                match next_:
                    case ViewReservationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'view reservation'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.schema_version) * float(self.grace_days), 2)

    def copy(self) -> ViewReservation:
        return ViewReservation(
            code=self.code,
            title=self.title,
            country=self.country,
            pinned=self.pinned,
            owner_team=self.owner_team,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            archived=self.archived,
            grace_days=self.grace_days,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_view_reservation(code: str, title: str) -> ViewReservation:
    """Starts a view reservation in status idle."""
    return ViewReservation(
        code=code,
        title=title,
        country="",
        pinned=False,
        owner_team="",
        schema_version=0,
        ends_at=0,
        archived=False,
        grace_days=0,
        timezone="",
        status=ViewReservationStatus.IDLE,
    )


class ViewReservationStore(Protocol):
    """Keeps view reservations by code."""

    def find(self, code: str) -> ViewReservation | None: ...

    def save(self, item: ViewReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewReservation]: ...


@dataclass
class MemoryViewReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewReservation]
    order: list[str]

    def find(self, code: str) -> ViewReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewReservation) -> None:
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

    def list(self) -> list[ViewReservation]:
        out: list[ViewReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_reservation_store() -> ViewReservationStore:
    return MemoryViewReservationStore(items={}, order=[])


@dataclass
class CachedViewReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewReservationStore
    entries: dict[str, ViewReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewReservation]:
        return self.inner.list()


def new_cached_view_reservation_store(
    inner: MemoryViewReservationStore,
    ttl: int,
    clock: Clock,
) -> ViewReservationStore:
    return CachedViewReservationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewReservationQuery:
    """Selects view reservations. Empty fields match all."""

    country: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewReservation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewReservation]) -> list[ViewReservation]:
        matched: list[ViewReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_reservations(store: ViewReservationStore, query: ViewReservationQuery) -> list[ViewReservation]:
    return query.apply(store.list())


class ViewReservationFactor(Protocol):
    """One step of the view reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewReservation, value: float) -> float: ...


@dataclass
class RoundingViewReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredViewReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ViewReservationSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: ViewReservation, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumViewReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ViewReservationEngine:
    """Runs the view reservation steps in order and keeps a trace of each."""

    steps: list[ViewReservationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ViewReservation) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_view_reservation_engine() -> ViewReservationEngine:
    return ViewReservationEngine(
        steps=[RoundingViewReservationAdjuster(step=1.0), TieredViewReservationAdjuster(bounds=[713.0, 4986.0, 6689.0, 7090.0], rates=[0.95, 0.88, 0.9, 0.94]), ViewReservationSchemaVersionOffsetAdjuster(weight=0.99), MinimumViewReservationAdjuster(minimum=13.3)],
        trace=[],
        floor=3.0,
        ceiling=55688.3,
    )


@dataclass
class ViewReservationReport:
    """Totals of view reservations by country."""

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


def build_view_reservation_report(title: str, items: list[ViewReservation], clock: Clock) -> ViewReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return ViewReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def view_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48706.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48706.0:
            break
        spent += amount
        accepted += 1
    return accepted


def view_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_view_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_view_reservation(score: float) -> str:
    """Names the band a view reservation score falls in."""
    if score < 39.9:
        return "low"
    if score < 69.6:
        return "minimal"
    if score < 82.4:
        return "ok"
    return "critical"


def summarize_primary_dimension_audits_for_reservation(items: list[PrimaryDimensionAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_view_reservations_from_audit(items: list[PrimaryDimensionAudit]) -> list[ViewReservation]:
    out: list[ViewReservation] = []
    for item in items:
        derived = new_view_reservation(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_view_reservation(item: ViewReservation) -> str:
    return classify_primary_dimension_audit(item.net_volume())
