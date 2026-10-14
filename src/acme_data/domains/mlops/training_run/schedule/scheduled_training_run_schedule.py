"""Scheduled training run schedules: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_milestone.lenient_rollback_milestone import (
    LenientRollbackMilestone,
    lenient_rollback_milestone_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledTrainingRunScheduleStatus(StrEnum):
    """Where a scheduled training run schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledTrainingRunSchedule:
    """A scheduled training run schedule as the training run team keeps it."""

    code: str
    title: str
    category: str
    ends_at: int
    notes: str
    starts_at: int
    sequence: int
    sample_rate: float
    status: ScheduledTrainingRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTrainingRunScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledTrainingRunScheduleStatus) -> bool:
        match self.status:
            case ScheduledTrainingRunScheduleStatus.PROPOSED:
                return next_ == ScheduledTrainingRunScheduleStatus.APPROVED
            case ScheduledTrainingRunScheduleStatus.APPROVED:
                match next_:
                    case ScheduledTrainingRunScheduleStatus.REJECTED:
                        return True
                return False
            case ScheduledTrainingRunScheduleStatus.REJECTED:
                return next_ == ScheduledTrainingRunScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledTrainingRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled training run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled training run schedule'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.sample_rate - float(self.sequence), 2)

    def copy(self) -> ScheduledTrainingRunSchedule:
        return ScheduledTrainingRunSchedule(
            code=self.code,
            title=self.title,
            category=self.category,
            ends_at=self.ends_at,
            notes=self.notes,
            starts_at=self.starts_at,
            sequence=self.sequence,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_training_run_schedule(code: str, title: str) -> ScheduledTrainingRunSchedule:
    """Starts a scheduled training run schedule in status proposed."""
    return ScheduledTrainingRunSchedule(
        code=code,
        title=title,
        category="",
        ends_at=0,
        notes="",
        starts_at=0,
        sequence=0,
        sample_rate=0.0,
        status=ScheduledTrainingRunScheduleStatus.PROPOSED,
    )


class ScheduledTrainingRunScheduleStore(Protocol):
    """Keeps scheduled training run schedules by code."""

    def find(self, code: str) -> ScheduledTrainingRunSchedule | None: ...

    def save(self, item: ScheduledTrainingRunSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledTrainingRunSchedule]: ...


@dataclass
class MemoryScheduledTrainingRunScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledTrainingRunSchedule]
    order: list[str]

    def find(self, code: str) -> ScheduledTrainingRunSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledTrainingRunSchedule) -> None:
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

    def list(self) -> list[ScheduledTrainingRunSchedule]:
        out: list[ScheduledTrainingRunSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_training_run_schedule_store() -> ScheduledTrainingRunScheduleStore:
    return MemoryScheduledTrainingRunScheduleStore(items={}, order=[])


@dataclass
class CachedScheduledTrainingRunScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledTrainingRunScheduleStore
    entries: dict[str, ScheduledTrainingRunSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledTrainingRunSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledTrainingRunSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledTrainingRunSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledTrainingRunSchedule]:
        return self.inner.list()


def new_cached_scheduled_training_run_schedule_store(
    inner: MemoryScheduledTrainingRunScheduleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledTrainingRunScheduleStore:
    return CachedScheduledTrainingRunScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledTrainingRunScheduleQuery:
    """Selects scheduled training run schedules. Empty fields match all."""

    category: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledTrainingRunSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledTrainingRunSchedule]) -> list[ScheduledTrainingRunSchedule]:
        matched: list[ScheduledTrainingRunSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_training_run_schedules(
    store: ScheduledTrainingRunScheduleStore,
    query: ScheduledTrainingRunScheduleQuery,
) -> list[ScheduledTrainingRunSchedule]:
    return query.apply(store.list())


class ScheduledTrainingRunScheduleAdjuster(Protocol):
    """One step of the scheduled training run schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledTrainingRunSchedule, value: float) -> float: ...


@dataclass
class ScheduledTrainingRunScheduleSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ScheduledTrainingRunSchedule, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapScheduledTrainingRunScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledTrainingRunSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingScheduledTrainingRunScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledTrainingRunSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledTrainingRunScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledTrainingRunSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledTrainingRunScheduleEngine:
    """Runs the scheduled training run schedule steps in order and keeps a trace of each."""

    steps: list[ScheduledTrainingRunScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledTrainingRunSchedule) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledTrainingRunSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_training_run_schedule_engine(flags: Registry) -> ScheduledTrainingRunScheduleEngine:
    return ScheduledTrainingRunScheduleEngine(
        steps=[ScheduledTrainingRunScheduleSampleRateOffsetAdjuster(weight=0.42), CapScheduledTrainingRunScheduleAdjuster(cap=7779.0), RoundingScheduledTrainingRunScheduleAdjuster(step=1.0), FlaggedScheduledTrainingRunScheduleAdjuster(flags=flags, flag="scheduled-training-run-schedule-regional", percent=2.5)],
        trace=[],
        floor=3.5,
        ceiling=52185.4,
    )


@dataclass
class ScheduledTrainingRunScheduleView:
    """How screens and exports show a scheduled training run schedule."""

    code: str
    title_text: str
    category_text: str
    ends_at: str
    notes: str
    starts_at: str
    sequence_text: str
    sample_rate_text: str
    status_label: str


def to_scheduled_training_run_schedule_view(item: ScheduledTrainingRunSchedule) -> ScheduledTrainingRunScheduleView:
    return ScheduledTrainingRunScheduleView(
        code=item.code,
        title_text=truncate(item.title, 120),
        category_text=truncate(item.category, 64),
        ends_at=str(item.ends_at),
        notes=item.notes,
        starts_at=str(item.starts_at),
        sequence_text=str(item.sequence),
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_training_run_schedule_views(
    items: list[ScheduledTrainingRunSchedule],
) -> list[ScheduledTrainingRunScheduleView]:
    views: list[ScheduledTrainingRunScheduleView] = []
    for item in items:
        views.append(to_scheduled_training_run_schedule_view(item))
    return views


def sum_scheduled_training_run_schedule_view(view: ScheduledTrainingRunScheduleView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_starts_at = int(view.starts_at)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_ends_at) + float(parsed_starts_at) + float(parsed_sequence)


@dataclass
class ScheduledTrainingRunScheduleReport:
    """Totals of scheduled training run schedules by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_scheduled_training_run_schedule_report(
    title: str,
    items: list[ScheduledTrainingRunSchedule],
    clock: Clock,
) -> ScheduledTrainingRunScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledTrainingRunScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_training_run_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-training-run-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_training_run_schedule_code(code: str) -> str:
    """Puts a scheduled training run schedule code in its canonical STRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STRS-"):
        return clean
    return f"STRS-{clean.replace(' ', '-')}"


def scheduled_training_run_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_lenient_rollback_milestones_for_schedule(items: list[LenientRollbackMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_training_run_schedules_from_milestone(
    items: list[LenientRollbackMilestone],
) -> list[ScheduledTrainingRunSchedule]:
    out: list[ScheduledTrainingRunSchedule] = []
    for item in items:
        derived = new_scheduled_training_run_schedule(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def compute_scheduled_training_run_schedule(item: ScheduledTrainingRunSchedule) -> str:
    return lenient_rollback_milestone_bucket(item.adjusted_load())
