"""Lenient profile snapshots: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientProfileSnapshotStatus(StrEnum):
    """Where a lenient profile snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientProfileSnapshot:
    """A lenient profile snapshot. Its code is unique within a tenant."""

    code: str
    title: str
    version: int
    dataset_id: str
    priority: int
    phone: str
    drift: float
    schema_version: int
    grace_days: int
    status: LenientProfileSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientProfileSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientProfileSnapshotStatus) -> bool:
        match self.status:
            case LenientProfileSnapshotStatus.PROPOSED:
                match next_:
                    case LenientProfileSnapshotStatus.APPROVED | LenientProfileSnapshotStatus.WITHDRAWN:
                        return True
                return False
            case LenientProfileSnapshotStatus.APPROVED:
                match next_:
                    case LenientProfileSnapshotStatus.REJECTED:
                        return True
                return False
            case LenientProfileSnapshotStatus.REJECTED:
                match next_:
                    case LenientProfileSnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientProfileSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient profile snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.grace_days) + self.drift, 2)

    def copy(self) -> LenientProfileSnapshot:
        return LenientProfileSnapshot(
            code=self.code,
            title=self.title,
            version=self.version,
            dataset_id=self.dataset_id,
            priority=self.priority,
            phone=self.phone,
            drift=self.drift,
            schema_version=self.schema_version,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_profile_snapshot(code: str, title: str) -> LenientProfileSnapshot:
    """Starts a lenient profile snapshot in status proposed."""
    return LenientProfileSnapshot(
        code=code,
        title=title,
        version=0,
        dataset_id="",
        priority=0,
        phone="",
        drift=0.0,
        schema_version=0,
        grace_days=0,
        status=LenientProfileSnapshotStatus.PROPOSED,
    )


class LenientProfileSnapshotStore(Protocol):
    """Keeps lenient profile snapshots by code."""

    def find(self, code: str) -> LenientProfileSnapshot | None: ...

    def save(self, item: LenientProfileSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientProfileSnapshot]: ...


@dataclass
class MemoryLenientProfileSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientProfileSnapshot]
    order: list[str]

    def find(self, code: str) -> LenientProfileSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientProfileSnapshot) -> None:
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

    def list(self) -> list[LenientProfileSnapshot]:
        out: list[LenientProfileSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_profile_snapshot_store() -> LenientProfileSnapshotStore:
    return MemoryLenientProfileSnapshotStore(items={}, order=[])


@dataclass
class CachedLenientProfileSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientProfileSnapshotStore
    entries: dict[str, LenientProfileSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientProfileSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientProfileSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientProfileSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientProfileSnapshot]:
        return self.inner.list()


def new_cached_lenient_profile_snapshot_store(
    inner: MemoryLenientProfileSnapshotStore,
    ttl: int,
    clock: Clock,
) -> LenientProfileSnapshotStore:
    return CachedLenientProfileSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientProfileSnapshotQuery:
    """Selects lenient profile snapshots. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientProfileSnapshot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientProfileSnapshot]) -> list[LenientProfileSnapshot]:
        matched: list[LenientProfileSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_profile_snapshots(
    store: LenientProfileSnapshotStore,
    query: LenientProfileSnapshotQuery,
) -> list[LenientProfileSnapshot]:
    return query.apply(store.list())


class LenientProfileSnapshotModifier(Protocol):
    """One step of the lenient profile snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientProfileSnapshot, value: float) -> float: ...


@dataclass
class RoundingLenientProfileSnapshotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientProfileSnapshot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientProfileSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientProfileSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleLenientProfileSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientProfileSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientProfileSnapshotDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: LenientProfileSnapshot, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class LenientProfileSnapshotEngine:
    """Runs the lenient profile snapshot steps in order and keeps a trace of each."""

    steps: list[LenientProfileSnapshotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientProfileSnapshot) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LenientProfileSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_profile_snapshot_engine() -> LenientProfileSnapshotEngine:
    return LenientProfileSnapshotEngine(
        steps=[RoundingLenientProfileSnapshotAdjuster(step=0.05), MinimumLenientProfileSnapshotAdjuster(minimum=16.8), TitleLenientProfileSnapshotAdjuster(factors={"retail": 0.98, "north": 0.85}), LenientProfileSnapshotDriftOffsetAdjuster(weight=1.45)],
        trace=[],
        floor=2.0,
        ceiling=69246.0,
    )


@dataclass
class LenientProfileSnapshotReport:
    """Totals of lenient profile snapshots by title."""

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


def build_lenient_profile_snapshot_report(
    title: str,
    items: list[LenientProfileSnapshot],
    clock: Clock,
) -> LenientProfileSnapshotReport:
    groups: dict[str, list[LenientProfileSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientProfileSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return LenientProfileSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_profile_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_lenient_profile_snapshot(score: float) -> str:
    """Names the band a lenient profile snapshot score falls in."""
    if score < 1.6:
        return "high"
    if score < 24.2:
        return "ok"
    if score < 65.5:
        return "critical"
    if score < 90.8:
        return "medium"
    return "elevated"


def lenient_profile_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_profile_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75100.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75100.0:
            break
        spent += amount
        accepted += 1
    return accepted
