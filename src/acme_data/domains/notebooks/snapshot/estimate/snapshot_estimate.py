"""Snapshot estimates: the record, its stores, calculation, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.exception.cell_run_threshold import (
    CellRunThreshold,
    normalize_cell_run_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SnapshotEstimateStatus(StrEnum):
    """Where a snapshot estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SnapshotEstimate:
    """A snapshot estimate. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    expires_at: int
    ends_at: int
    source: str
    owner_team: str
    sample_rate: float
    minimum: float
    drift: float
    version: int
    status: SnapshotEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SnapshotEstimateStatus) -> bool:
        match self.status:
            case SnapshotEstimateStatus.PROPOSED:
                match next_:
                    case SnapshotEstimateStatus.REJECTED:
                        return True
                return False
            case SnapshotEstimateStatus.APPROVED:
                return next_ == SnapshotEstimateStatus.REJECTED or next_ == SnapshotEstimateStatus.WITHDRAWN
            case SnapshotEstimateStatus.REJECTED:
                match next_:
                    case SnapshotEstimateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'snapshot estimate'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.drift - float(self.ends_at), 2)

    def copy(self) -> SnapshotEstimate:
        return SnapshotEstimate(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            expires_at=self.expires_at,
            ends_at=self.ends_at,
            source=self.source,
            owner_team=self.owner_team,
            sample_rate=self.sample_rate,
            minimum=self.minimum,
            drift=self.drift,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_snapshot_estimate(code: str, title: str) -> SnapshotEstimate:
    """Starts a snapshot estimate in status proposed."""
    return SnapshotEstimate(
        code=code,
        title=title,
        maximum=0.0,
        expires_at=0,
        ends_at=0,
        source="",
        owner_team="",
        sample_rate=0.0,
        minimum=0.0,
        drift=0.0,
        version=0,
        status=SnapshotEstimateStatus.PROPOSED,
    )


class SnapshotEstimateStore(Protocol):
    """Keeps snapshot estimates by code."""

    def find(self, code: str) -> SnapshotEstimate | None: ...

    def save(self, item: SnapshotEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotEstimate]: ...


@dataclass
class MemorySnapshotEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotEstimate]
    order: list[str]

    def find(self, code: str) -> SnapshotEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotEstimate) -> None:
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

    def list(self) -> list[SnapshotEstimate]:
        out: list[SnapshotEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_estimate_store() -> SnapshotEstimateStore:
    return MemorySnapshotEstimateStore(items={}, order=[])


@dataclass
class CachedSnapshotEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotEstimateStore
    entries: dict[str, SnapshotEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotEstimate]:
        return self.inner.list()


def new_cached_snapshot_estimate_store(
    inner: MemorySnapshotEstimateStore,
    ttl: int,
    clock: Clock,
) -> SnapshotEstimateStore:
    return CachedSnapshotEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotEstimateQuery:
    """Selects snapshot estimates. Empty fields match all."""

    source: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotEstimate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotEstimate]) -> list[SnapshotEstimate]:
        matched: list[SnapshotEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_estimates(store: SnapshotEstimateStore, query: SnapshotEstimateQuery) -> list[SnapshotEstimate]:
    return query.apply(store.list())


class SnapshotEstimateFactor(Protocol):
    """One step of the snapshot estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotEstimate, value: float) -> float: ...


@dataclass
class TieredSnapshotEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SnapshotEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SnapshotEstimateVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: SnapshotEstimate, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class PercentSnapshotEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SnapshotEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceSnapshotEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SnapshotEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSnapshotEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSnapshotEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SnapshotEstimateEngine:
    """Runs the snapshot estimate steps in order and keeps a trace of each."""

    steps: list[SnapshotEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SnapshotEstimate) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_snapshot_estimate_engine() -> SnapshotEstimateEngine:
    return SnapshotEstimateEngine(
        steps=[TieredSnapshotEstimateAdjuster(bounds=[5318.0, 8610.0, 9210.0], rates=[0.98, 1.1, 0.94]), SnapshotEstimateVersionOffsetAdjuster(weight=0.31), PercentSnapshotEstimateAdjuster(percent=-10.5), SourceSnapshotEstimateAdjuster(factors={"west": 0.73, "south": 0.72}), RoundingSnapshotEstimateAdjuster(step=0.5), MinimumSnapshotEstimateAdjuster(minimum=19.3)],
        trace=[],
        floor=4.8,
        ceiling=30703.9,
    )


def snapshot_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 41084.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 41084.0:
            break
        spent += amount
        accepted += 1
    return accepted


def snapshot_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_snapshot_estimate(score: float) -> str:
    """Names the band a snapshot estimate score falls in."""
    if score < 1.4:
        return "low"
    if score < 22.8:
        return "high"
    if score < 60.6:
        return "medium"
    if score < 70.4:
        return "critical"
    return "watch"


def merge_snapshot_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cell_run_thresholds_for_estimate(items: list[CellRunThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_snapshot_estimates_from_threshold(items: list[CellRunThreshold]) -> list[SnapshotEstimate]:
    out: list[SnapshotEstimate] = []
    for item in items:
        derived = new_snapshot_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_snapshot_estimate(item: SnapshotEstimate) -> str:
    return normalize_cell_run_threshold_code(item.code)
