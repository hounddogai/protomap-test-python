"""Strict variant schedules: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictVariantScheduleStatus(StrEnum):
    """Where a strict variant schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictVariantSchedule:
    """One strict variant schedule, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    duration_minutes: int
    accuracy: float
    model_id: str
    title: str
    weight: float
    priority: int
    checksum: str
    status: StrictVariantScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictVariantScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictVariantScheduleStatus) -> bool:
        match self.status:
            case StrictVariantScheduleStatus.NEW:
                match next_:
                    case StrictVariantScheduleStatus.RUNNING:
                        return True
                return False
            case StrictVariantScheduleStatus.QUEUED:
                return next_ == StrictVariantScheduleStatus.DONE
            case StrictVariantScheduleStatus.RUNNING:
                return next_ == StrictVariantScheduleStatus.DONE or next_ == StrictVariantScheduleStatus.FAILED
            case StrictVariantScheduleStatus.DONE:
                return next_ == StrictVariantScheduleStatus.FAILED
        return False

    def move_to(self, next_: StrictVariantScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict variant schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict variant schedule'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) - self.accuracy, 2)

    def copy(self) -> StrictVariantSchedule:
        return StrictVariantSchedule(
            code=self.code,
            name=self.name,
            visible=self.visible,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            model_id=self.model_id,
            title=self.title,
            weight=self.weight,
            priority=self.priority,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_variant_schedule(code: str, name: str) -> StrictVariantSchedule:
    """Starts a strict variant schedule in status new."""
    return StrictVariantSchedule(
        code=code,
        name=name,
        visible=False,
        duration_minutes=0,
        accuracy=0.0,
        model_id="",
        title="",
        weight=0.0,
        priority=0,
        checksum="",
        status=StrictVariantScheduleStatus.NEW,
    )


class StrictVariantScheduleStore(Protocol):
    """Keeps strict variant schedules by code."""

    def find(self, code: str) -> StrictVariantSchedule | None: ...

    def save(self, item: StrictVariantSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictVariantSchedule]: ...


@dataclass
class MemoryStrictVariantScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictVariantSchedule]
    order: list[str]

    def find(self, code: str) -> StrictVariantSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictVariantSchedule) -> None:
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

    def list(self) -> list[StrictVariantSchedule]:
        out: list[StrictVariantSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_variant_schedule_store() -> StrictVariantScheduleStore:
    return MemoryStrictVariantScheduleStore(items={}, order=[])


@dataclass
class CachedStrictVariantScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictVariantScheduleStore
    entries: dict[str, StrictVariantSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictVariantSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictVariantSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictVariantSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictVariantSchedule]:
        return self.inner.list()


def new_cached_strict_variant_schedule_store(
    inner: MemoryStrictVariantScheduleStore,
    ttl: int,
    clock: Clock,
) -> StrictVariantScheduleStore:
    return CachedStrictVariantScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictVariantScheduleQuery:
    """Selects strict variant schedules. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictVariantSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictVariantSchedule]) -> list[StrictVariantSchedule]:
        matched: list[StrictVariantSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_variant_schedules(
    store: StrictVariantScheduleStore,
    query: StrictVariantScheduleQuery,
) -> list[StrictVariantSchedule]:
    return query.apply(store.list())


class StrictVariantScheduleFactor(Protocol):
    """One step of the strict variant schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictVariantSchedule, value: float) -> float: ...


@dataclass
class MinimumStrictVariantScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictVariantSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameStrictVariantScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StrictVariantSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictVariantScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictVariantSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStrictVariantScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictVariantSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictVariantScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictVariantSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictVariantScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictVariantSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictVariantScheduleEngine:
    """Runs the strict variant schedule steps in order and keeps a trace of each."""

    steps: list[StrictVariantScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictVariantSchedule) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictVariantSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_variant_schedule_engine(flags: Registry) -> StrictVariantScheduleEngine:
    return StrictVariantScheduleEngine(
        steps=[MinimumStrictVariantScheduleAdjuster(minimum=6.7), NameStrictVariantScheduleAdjuster(factors={"south": 0.89}), TieredStrictVariantScheduleAdjuster(bounds=[2202.0, 5707.0, 9934.0], rates=[0.81, 1.17, 1.0]), PercentStrictVariantScheduleAdjuster(percent=8.7), RoundingStrictVariantScheduleAdjuster(step=1.0), FlaggedStrictVariantScheduleAdjuster(flags=flags, flag="strict-variant-schedule-strict", percent=3.5)],
        trace=[],
        floor=3.6,
        ceiling=64913.4,
    )


@dataclass
class StrictVariantScheduleReport:
    """Totals of strict variant schedules by name."""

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


def build_strict_variant_schedule_report(
    title: str,
    items: list[StrictVariantSchedule],
    clock: Clock,
) -> StrictVariantScheduleReport:
    groups: dict[str, list[StrictVariantSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictVariantSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return StrictVariantScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_variant_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44299.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44299.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_variant_schedule(score: float) -> str:
    """Names the band a strict variant schedule score falls in."""
    if score < 28.7:
        return "high"
    if score < 40.7:
        return "watch"
    if score < 54.2:
        return "minimal"
    if score < 85.3:
        return "elevated"
    return "low"
