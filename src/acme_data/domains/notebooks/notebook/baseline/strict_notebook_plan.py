"""Strict notebook plans: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictNotebookPlanStatus(StrEnum):
    """Where a strict notebook plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictNotebookPlan:
    """The record of a strict notebook plan and its current status."""

    code: str
    label: str
    minimum: float
    unit: str
    watermark: int
    sample_rate: float
    attempts: int
    source: str
    ends_at: int
    null_ratio: float
    status: StrictNotebookPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictNotebookPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictNotebookPlanStatus) -> bool:
        match self.status:
            case StrictNotebookPlanStatus.IDLE:
                return next_ == StrictNotebookPlanStatus.DRAINING or next_ == StrictNotebookPlanStatus.STOPPED
            case StrictNotebookPlanStatus.WARMING:
                match next_:
                    case StrictNotebookPlanStatus.DRAINING:
                        return True
                return False
            case StrictNotebookPlanStatus.READY:
                match next_:
                    case StrictNotebookPlanStatus.STOPPED:
                        return True
                return False
            case StrictNotebookPlanStatus.DRAINING:
                return next_ == StrictNotebookPlanStatus.STOPPED
        return False

    def move_to(self, next_: StrictNotebookPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict notebook plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.attempts) + self.minimum, 2)

    def copy(self) -> StrictNotebookPlan:
        return StrictNotebookPlan(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            unit=self.unit,
            watermark=self.watermark,
            sample_rate=self.sample_rate,
            attempts=self.attempts,
            source=self.source,
            ends_at=self.ends_at,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_notebook_plan(code: str, label: str) -> StrictNotebookPlan:
    """Starts a strict notebook plan in status idle."""
    return StrictNotebookPlan(
        code=code,
        label=label,
        minimum=0.0,
        unit="",
        watermark=0,
        sample_rate=0.0,
        attempts=0,
        source="",
        ends_at=0,
        null_ratio=0.0,
        status=StrictNotebookPlanStatus.IDLE,
    )


class StrictNotebookPlanStore(Protocol):
    """Keeps strict notebook plans by code."""

    def find(self, code: str) -> StrictNotebookPlan | None: ...

    def save(self, item: StrictNotebookPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictNotebookPlan]: ...


@dataclass
class MemoryStrictNotebookPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictNotebookPlan]
    order: list[str]

    def find(self, code: str) -> StrictNotebookPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictNotebookPlan) -> None:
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

    def list(self) -> list[StrictNotebookPlan]:
        out: list[StrictNotebookPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_notebook_plan_store() -> StrictNotebookPlanStore:
    return MemoryStrictNotebookPlanStore(items={}, order=[])


@dataclass
class CachedStrictNotebookPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictNotebookPlanStore
    entries: dict[str, StrictNotebookPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictNotebookPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictNotebookPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictNotebookPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictNotebookPlan]:
        return self.inner.list()


def new_cached_strict_notebook_plan_store(
    inner: MemoryStrictNotebookPlanStore,
    ttl: int,
    clock: Clock,
) -> StrictNotebookPlanStore:
    return CachedStrictNotebookPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictNotebookPlanQuery:
    """Selects strict notebook plans. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictNotebookPlan) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictNotebookPlan]) -> list[StrictNotebookPlan]:
        matched: list[StrictNotebookPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_notebook_plans(
    store: StrictNotebookPlanStore,
    query: StrictNotebookPlanQuery,
) -> list[StrictNotebookPlan]:
    return query.apply(store.list())


class StrictNotebookPlanAdjuster(Protocol):
    """One step of the strict notebook plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictNotebookPlan, value: float) -> float: ...


@dataclass
class CapStrictNotebookPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictNotebookPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStrictNotebookPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictNotebookPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictNotebookPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictNotebookPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStrictNotebookPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictNotebookPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictNotebookPlanWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: StrictNotebookPlan, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class UnitStrictNotebookPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: StrictNotebookPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictNotebookPlanEngine:
    """Runs the strict notebook plan steps in order and keeps a trace of each."""

    steps: list[StrictNotebookPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictNotebookPlan) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictNotebookPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_notebook_plan_engine(flags: Registry) -> StrictNotebookPlanEngine:
    return StrictNotebookPlanEngine(
        steps=[CapStrictNotebookPlanAdjuster(cap=24331.0), TieredStrictNotebookPlanAdjuster(bounds=[1173.0, 4192.0, 6391.0], rates=[0.97, 0.93, 1.19]), FlaggedStrictNotebookPlanAdjuster(flags=flags, flag="strict-notebook-plan-capped", percent=9.2), PercentStrictNotebookPlanAdjuster(percent=-3.4), StrictNotebookPlanWatermarkOffsetAdjuster(weight=1.75), UnitStrictNotebookPlanAdjuster(factors={"north": 1.37, "east": 1.27, "west": 1.37})],
        trace=[],
        floor=4.8,
        ceiling=64249.4,
    )


@dataclass
class StrictNotebookPlanReport:
    """Totals of strict notebook plans by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_strict_notebook_plan_report(
    title: str,
    items: list[StrictNotebookPlan],
    clock: Clock,
) -> StrictNotebookPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictNotebookPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_notebook_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_strict_notebook_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_notebook_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
