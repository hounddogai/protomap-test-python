"""Strict metric rollups: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictMetricRollupStatus(StrEnum):
    """Where a strict metric rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictMetricRollup:
    """One strict metric rollup, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    ratio: float
    row_count: int
    status: StrictMetricRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMetricRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictMetricRollupStatus) -> bool:
        match self.status:
            case StrictMetricRollupStatus.PLANNED:
                return next_ == StrictMetricRollupStatus.CANCELLED
            case StrictMetricRollupStatus.SCHEDULED:
                return next_ == StrictMetricRollupStatus.COMPLETED or next_ == StrictMetricRollupStatus.CANCELLED
            case StrictMetricRollupStatus.IN_PROGRESS:
                return next_ == StrictMetricRollupStatus.COMPLETED or next_ == StrictMetricRollupStatus.CANCELLED
            case StrictMetricRollupStatus.COMPLETED:
                match next_:
                    case StrictMetricRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMetricRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict metric rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict metric rollup'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) - self.ratio, 2)

    def copy(self) -> StrictMetricRollup:
        return StrictMetricRollup(
            code=self.code,
            label=self.label,
            segment=self.segment,
            ratio=self.ratio,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_metric_rollup(code: str, label: str) -> StrictMetricRollup:
    """Starts a strict metric rollup in status planned."""
    return StrictMetricRollup(
        code=code,
        label=label,
        segment="",
        ratio=0.0,
        row_count=0,
        status=StrictMetricRollupStatus.PLANNED,
    )


class StrictMetricRollupStore(Protocol):
    """Keeps strict metric rollups by code."""

    def find(self, code: str) -> StrictMetricRollup | None: ...

    def save(self, item: StrictMetricRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMetricRollup]: ...


@dataclass
class MemoryStrictMetricRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMetricRollup]
    order: list[str]

    def find(self, code: str) -> StrictMetricRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMetricRollup) -> None:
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

    def list(self) -> list[StrictMetricRollup]:
        out: list[StrictMetricRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_metric_rollup_store() -> StrictMetricRollupStore:
    return MemoryStrictMetricRollupStore(items={}, order=[])


@dataclass
class CachedStrictMetricRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMetricRollupStore
    entries: dict[str, StrictMetricRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMetricRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMetricRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMetricRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMetricRollup]:
        return self.inner.list()


def new_cached_strict_metric_rollup_store(
    inner: MemoryStrictMetricRollupStore,
    ttl: int,
    clock: Clock,
) -> StrictMetricRollupStore:
    return CachedStrictMetricRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMetricRollupQuery:
    """Selects strict metric rollups. Empty fields match all."""

    segment: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMetricRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMetricRollup]) -> list[StrictMetricRollup]:
        matched: list[StrictMetricRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_metric_rollups(
    store: StrictMetricRollupStore,
    query: StrictMetricRollupQuery,
) -> list[StrictMetricRollup]:
    return query.apply(store.list())


class StrictMetricRollupStep(Protocol):
    """One step of the strict metric rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMetricRollup, value: float) -> float: ...


@dataclass
class PercentStrictMetricRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictMetricRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictMetricRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictMetricRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictMetricRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictMetricRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentStrictMetricRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: StrictMetricRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictMetricRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMetricRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictMetricRollupEngine:
    """Runs the strict metric rollup steps in order and keeps a trace of each."""

    steps: list[StrictMetricRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictMetricRollup) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictMetricRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_metric_rollup_engine(flags: Registry) -> StrictMetricRollupEngine:
    return StrictMetricRollupEngine(
        steps=[PercentStrictMetricRollupAdjuster(percent=-4.6), FlaggedStrictMetricRollupAdjuster(flags=flags, flag="strict-metric-rollup-primary", percent=9.9), RoundingStrictMetricRollupAdjuster(step=0.5), SegmentStrictMetricRollupAdjuster(factors={"north": 0.82, "online": 1.11}), TieredStrictMetricRollupAdjuster(bounds=[521.0, 6629.0, 7177.0], rates=[0.9, 0.84, 1.17])],
        trace=[],
        floor=0.9,
        ceiling=41816.6,
    )


@dataclass
class StrictMetricRollupReport:
    """Totals of strict metric rollups by segment."""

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


def build_strict_metric_rollup_report(
    title: str,
    items: list[StrictMetricRollup],
    clock: Clock,
) -> StrictMetricRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictMetricRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_metric_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_metric_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21073.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21073.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_metric_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_strict_metric_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
