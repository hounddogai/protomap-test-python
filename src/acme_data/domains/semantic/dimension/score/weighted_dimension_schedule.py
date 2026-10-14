"""Weighted dimension schedules: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedDimensionScheduleStatus(StrEnum):
    """Where a weighted dimension schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedDimensionSchedule:
    """One weighted dimension schedule, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    revision: int
    starts_at: int
    sample_rate: float
    sequence: int
    bytes_scanned: int
    status: WeightedDimensionScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDimensionScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedDimensionScheduleStatus) -> bool:
        match self.status:
            case WeightedDimensionScheduleStatus.IDLE:
                match next_:
                    case WeightedDimensionScheduleStatus.WARMING:
                        return True
                return False
            case WeightedDimensionScheduleStatus.WARMING:
                match next_:
                    case WeightedDimensionScheduleStatus.READY | WeightedDimensionScheduleStatus.STOPPED:
                        return True
                return False
            case WeightedDimensionScheduleStatus.READY:
                match next_:
                    case WeightedDimensionScheduleStatus.DRAINING | WeightedDimensionScheduleStatus.STOPPED:
                        return True
                return False
            case WeightedDimensionScheduleStatus.DRAINING:
                return next_ == WeightedDimensionScheduleStatus.STOPPED
        return False

    def move_to(self, next_: WeightedDimensionScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted dimension schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'weighted dimension schedule'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.starts_at) * float(self.bytes_scanned), 2)

    def copy(self) -> WeightedDimensionSchedule:
        return WeightedDimensionSchedule(
            code=self.code,
            label=self.label,
            title=self.title,
            revision=self.revision,
            starts_at=self.starts_at,
            sample_rate=self.sample_rate,
            sequence=self.sequence,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_dimension_schedule(code: str, label: str) -> WeightedDimensionSchedule:
    """Starts a weighted dimension schedule in status idle."""
    return WeightedDimensionSchedule(
        code=code,
        label=label,
        title="",
        revision=0,
        starts_at=0,
        sample_rate=0.0,
        sequence=0,
        bytes_scanned=0,
        status=WeightedDimensionScheduleStatus.IDLE,
    )


class WeightedDimensionScheduleRule(Protocol):
    """A rule a weighted dimension schedule must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDimensionSchedule) -> list[str]: ...


@dataclass
class WeightedDimensionScheduleSequenceRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDimensionSchedule) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedDimensionScheduleCodeLengthRule:
    max_length: int

    def check(self, item: WeightedDimensionSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDimensionScheduleLabelLengthRule:
    max_length: int

    def check(self, item: WeightedDimensionSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDimensionScheduleValidator:
    """Runs every rule of a weighted dimension schedule."""

    rules: list[WeightedDimensionScheduleRule]

    def validate(self, item: WeightedDimensionSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedDimensionSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDimensionSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_dimension_schedule_validator() -> WeightedDimensionScheduleValidator:
    return WeightedDimensionScheduleValidator(
        rules=[WeightedDimensionScheduleSequenceRangeRule(min=64, max=3600), WeightedDimensionScheduleCodeLengthRule(max_length=32), WeightedDimensionScheduleLabelLengthRule(max_length=32)],
    )


class WeightedDimensionScheduleStore(Protocol):
    """Keeps weighted dimension schedules by code."""

    def find(self, code: str) -> WeightedDimensionSchedule | None: ...

    def save(self, item: WeightedDimensionSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedDimensionSchedule]: ...


@dataclass
class MemoryWeightedDimensionScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedDimensionSchedule]
    order: list[str]

    def find(self, code: str) -> WeightedDimensionSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedDimensionSchedule) -> None:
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

    def list(self) -> list[WeightedDimensionSchedule]:
        out: list[WeightedDimensionSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_dimension_schedule_store() -> WeightedDimensionScheduleStore:
    return MemoryWeightedDimensionScheduleStore(items={}, order=[])


@dataclass
class CachedWeightedDimensionScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedDimensionScheduleStore
    entries: dict[str, WeightedDimensionSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedDimensionSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedDimensionSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedDimensionSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedDimensionSchedule]:
        return self.inner.list()


def new_cached_weighted_dimension_schedule_store(
    inner: MemoryWeightedDimensionScheduleStore,
    ttl: int,
    clock: Clock,
) -> WeightedDimensionScheduleStore:
    return CachedWeightedDimensionScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedDimensionScheduleQuery:
    """Selects weighted dimension schedules. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedDimensionSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedDimensionSchedule]) -> list[WeightedDimensionSchedule]:
        matched: list[WeightedDimensionSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_dimension_schedules(
    store: WeightedDimensionScheduleStore,
    query: WeightedDimensionScheduleQuery,
) -> list[WeightedDimensionSchedule]:
    return query.apply(store.list())


class WeightedDimensionScheduleFactor(Protocol):
    """One step of the weighted dimension schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedDimensionSchedule, value: float) -> float: ...


@dataclass
class RoundingWeightedDimensionScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedDimensionSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedDimensionScheduleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: WeightedDimensionSchedule, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class FlaggedWeightedDimensionScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedDimensionSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedDimensionScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedDimensionSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedDimensionScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedDimensionSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedDimensionScheduleEngine:
    """Runs the weighted dimension schedule steps in order and keeps a trace of each."""

    steps: list[WeightedDimensionScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedDimensionSchedule) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[WeightedDimensionSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_dimension_schedule_engine(flags: Registry) -> WeightedDimensionScheduleEngine:
    return WeightedDimensionScheduleEngine(
        steps=[RoundingWeightedDimensionScheduleAdjuster(step=0.5), WeightedDimensionScheduleStartsAtOffsetAdjuster(weight=0.84), FlaggedWeightedDimensionScheduleAdjuster(flags=flags, flag="weighted-dimension-schedule-global", percent=-2.6), MinimumWeightedDimensionScheduleAdjuster(minimum=17.2), PercentWeightedDimensionScheduleAdjuster(percent=-11.2)],
        trace=[],
        floor=4.8,
        ceiling=65715.1,
    )


@dataclass
class WeightedDimensionScheduleReport:
    """Totals of weighted dimension schedules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_dimension_schedule_report(
    title: str,
    items: list[WeightedDimensionSchedule],
    clock: Clock,
) -> WeightedDimensionScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedDimensionScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_dimension_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78628.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78628.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_dimension_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
