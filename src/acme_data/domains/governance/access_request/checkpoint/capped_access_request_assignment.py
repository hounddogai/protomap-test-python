"""Capped access request assignments: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAccessRequestAssignmentStatus(StrEnum):
    """Where a capped access request assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedAccessRequestAssignment:
    """A capped access request assignment. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    schema_version: int
    sample_rate: float
    segment: str
    ratio: float
    reviewer: str
    priority: int
    freshness_hours: int
    amount: float
    status: CappedAccessRequestAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAccessRequestAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedAccessRequestAssignmentStatus) -> bool:
        match self.status:
            case CappedAccessRequestAssignmentStatus.NEW:
                return next_ == CappedAccessRequestAssignmentStatus.QUEUED or next_ == CappedAccessRequestAssignmentStatus.FAILED
            case CappedAccessRequestAssignmentStatus.QUEUED:
                return next_ == CappedAccessRequestAssignmentStatus.FAILED
            case CappedAccessRequestAssignmentStatus.RUNNING:
                match next_:
                    case CappedAccessRequestAssignmentStatus.DONE | CappedAccessRequestAssignmentStatus.FAILED:
                        return True
                return False
            case CappedAccessRequestAssignmentStatus.DONE:
                return next_ == CappedAccessRequestAssignmentStatus.FAILED
        return False

    def move_to(self, next_: CappedAccessRequestAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped access request assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'capped access request assignment'} {self.code}"

    def net_total(self) -> float:
        return round(self.amount * float(self.freshness_hours), 2)

    def copy(self) -> CappedAccessRequestAssignment:
        return CappedAccessRequestAssignment(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            schema_version=self.schema_version,
            sample_rate=self.sample_rate,
            segment=self.segment,
            ratio=self.ratio,
            reviewer=self.reviewer,
            priority=self.priority,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_capped_access_request_assignment(code: str, name: str) -> CappedAccessRequestAssignment:
    """Starts a capped access request assignment in status new."""
    return CappedAccessRequestAssignment(
        code=code,
        name=name,
        quantity=0,
        schema_version=0,
        sample_rate=0.0,
        segment="",
        ratio=0.0,
        reviewer="",
        priority=0,
        freshness_hours=0,
        amount=0.0,
        status=CappedAccessRequestAssignmentStatus.NEW,
    )


class CappedAccessRequestAssignmentStore(Protocol):
    """Keeps capped access request assignments by code."""

    def find(self, code: str) -> CappedAccessRequestAssignment | None: ...

    def save(self, item: CappedAccessRequestAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedAccessRequestAssignment]: ...


@dataclass
class MemoryCappedAccessRequestAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedAccessRequestAssignment]
    order: list[str]

    def find(self, code: str) -> CappedAccessRequestAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedAccessRequestAssignment) -> None:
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

    def list(self) -> list[CappedAccessRequestAssignment]:
        out: list[CappedAccessRequestAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_access_request_assignment_store() -> CappedAccessRequestAssignmentStore:
    return MemoryCappedAccessRequestAssignmentStore(items={}, order=[])


@dataclass
class CachedCappedAccessRequestAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedAccessRequestAssignmentStore
    entries: dict[str, CappedAccessRequestAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedAccessRequestAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedAccessRequestAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedAccessRequestAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedAccessRequestAssignment]:
        return self.inner.list()


def new_cached_capped_access_request_assignment_store(
    inner: MemoryCappedAccessRequestAssignmentStore,
    ttl: int,
    clock: Clock,
) -> CappedAccessRequestAssignmentStore:
    return CachedCappedAccessRequestAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedAccessRequestAssignmentQuery:
    """Selects capped access request assignments. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedAccessRequestAssignment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedAccessRequestAssignment]) -> list[CappedAccessRequestAssignment]:
        matched: list[CappedAccessRequestAssignment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_access_request_assignments(
    store: CappedAccessRequestAssignmentStore,
    query: CappedAccessRequestAssignmentQuery,
) -> list[CappedAccessRequestAssignment]:
    return query.apply(store.list())


class CappedAccessRequestAssignmentAdjuster(Protocol):
    """One step of the capped access request assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAccessRequestAssignment, value: float) -> float: ...


@dataclass
class RoundingCappedAccessRequestAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedAccessRequestAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedAccessRequestAssignmentPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: CappedAccessRequestAssignment, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredCappedAccessRequestAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedAccessRequestAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedAccessRequestAssignmentEngine:
    """Runs the capped access request assignment steps in order and keeps a trace of each."""

    steps: list[CappedAccessRequestAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedAccessRequestAssignment) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedAccessRequestAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_access_request_assignment_engine() -> CappedAccessRequestAssignmentEngine:
    return CappedAccessRequestAssignmentEngine(
        steps=[RoundingCappedAccessRequestAssignmentAdjuster(step=5.0), CappedAccessRequestAssignmentPriorityOffsetAdjuster(weight=1.14), TieredCappedAccessRequestAssignmentAdjuster(bounds=[2822.0, 4859.0, 5534.0], rates=[0.86, 1.15, 1.1])],
        trace=[],
        floor=1.0,
        ceiling=62492.0,
    )


@dataclass
class CappedAccessRequestAssignmentReport:
    """Totals of capped access request assignments by segment."""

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


def build_capped_access_request_assignment_report(
    title: str,
    items: list[CappedAccessRequestAssignment],
    clock: Clock,
) -> CappedAccessRequestAssignmentReport:
    groups: dict[str, list[CappedAccessRequestAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedAccessRequestAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return CappedAccessRequestAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_access_request_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def capped_access_request_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
