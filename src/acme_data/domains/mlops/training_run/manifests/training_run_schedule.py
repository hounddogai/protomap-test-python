"""Training run schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunScheduleStatus(StrEnum):
    """Where a training run schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TrainingRunSchedule:
    """One training run schedule, with what the planners need to act on it."""

    code: str
    title: str
    archived: bool
    notes: str
    null_ratio: float
    source: str
    maximum: float
    visible: bool
    ends_at: int
    active: bool
    status: TrainingRunScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunScheduleStatus) -> bool:
        match self.status:
            case TrainingRunScheduleStatus.PLANNED:
                return next_ == TrainingRunScheduleStatus.COMPLETED
            case TrainingRunScheduleStatus.SCHEDULED:
                return next_ == TrainingRunScheduleStatus.IN_PROGRESS
            case TrainingRunScheduleStatus.IN_PROGRESS:
                match next_:
                    case TrainingRunScheduleStatus.CANCELLED:
                        return True
                return False
            case TrainingRunScheduleStatus.COMPLETED:
                match next_:
                    case TrainingRunScheduleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_value(self) -> float:
        return round(float(self.ends_at) + self.null_ratio, 2)

    def copy(self) -> TrainingRunSchedule:
        return TrainingRunSchedule(
            code=self.code,
            title=self.title,
            archived=self.archived,
            notes=self.notes,
            null_ratio=self.null_ratio,
            source=self.source,
            maximum=self.maximum,
            visible=self.visible,
            ends_at=self.ends_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_training_run_schedule(code: str, title: str) -> TrainingRunSchedule:
    """Starts a training run schedule in status planned."""
    return TrainingRunSchedule(
        code=code,
        title=title,
        archived=False,
        notes="",
        null_ratio=0.0,
        source="",
        maximum=0.0,
        visible=False,
        ends_at=0,
        active=False,
        status=TrainingRunScheduleStatus.PLANNED,
    )


class TrainingRunScheduleRule(Protocol):
    """A rule a training run schedule must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunSchedule) -> list[str]: ...


@dataclass
class TrainingRunScheduleNotesLengthRule:
    max_length: int

    def check(self, item: TrainingRunSchedule) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TrainingRunSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class TrainingRunScheduleCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunScheduleRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunScheduleTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunScheduleValidator:
    """Runs every rule of a training run schedule."""

    rules: list[TrainingRunScheduleRule]

    def validate(self, item: TrainingRunSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_schedule_validator() -> TrainingRunScheduleValidator:
    return TrainingRunScheduleValidator(
        rules=[TrainingRunScheduleNotesLengthRule(max_length=86400), TrainingRunScheduleAllowedCodeRule(allowed=["strict", "batched", "default"]), TrainingRunScheduleCodeLengthRule(max_length=3600), TrainingRunScheduleRequiredCodeRule(message="training run schedule needs a value"), TrainingRunScheduleTitleLengthRule(max_length=32)],
    )


class TrainingRunScheduleStore(Protocol):
    """Keeps training run schedules by code."""

    def find(self, code: str) -> TrainingRunSchedule | None: ...

    def save(self, item: TrainingRunSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunSchedule]: ...


@dataclass
class MemoryTrainingRunScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunSchedule]
    order: list[str]

    def find(self, code: str) -> TrainingRunSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunSchedule) -> None:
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

    def list(self) -> list[TrainingRunSchedule]:
        out: list[TrainingRunSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_schedule_store() -> TrainingRunScheduleStore:
    return MemoryTrainingRunScheduleStore(items={}, order=[])


@dataclass
class CachedTrainingRunScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunScheduleStore
    entries: dict[str, TrainingRunSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunSchedule]:
        return self.inner.list()


def new_cached_training_run_schedule_store(
    inner: MemoryTrainingRunScheduleStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunScheduleStore:
    return CachedTrainingRunScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunScheduleQuery:
    """Selects training run schedules. Empty fields match all."""

    source: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunSchedule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunSchedule]) -> list[TrainingRunSchedule]:
        matched: list[TrainingRunSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_schedules(
    store: TrainingRunScheduleStore,
    query: TrainingRunScheduleQuery,
) -> list[TrainingRunSchedule]:
    return query.apply(store.list())


class TrainingRunScheduleFactor(Protocol):
    """One step of the training run schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunSchedule, value: float) -> float: ...


@dataclass
class TrainingRunScheduleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: TrainingRunSchedule, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class FlaggedTrainingRunScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTrainingRunScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TrainingRunScheduleEngine:
    """Runs the training run schedule steps in order and keeps a trace of each."""

    steps: list[TrainingRunScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TrainingRunSchedule) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[TrainingRunSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_training_run_schedule_engine(flags: Registry) -> TrainingRunScheduleEngine:
    return TrainingRunScheduleEngine(
        steps=[TrainingRunScheduleEndsAtOffsetAdjuster(weight=1.59), FlaggedTrainingRunScheduleAdjuster(flags=flags, flag="training-run-schedule-rolling", percent=3.9), CapTrainingRunScheduleAdjuster(cap=4561.0)],
        trace=[],
        floor=4.8,
        ceiling=82219.2,
    )


@dataclass
class TrainingRunScheduleView:
    """How screens and exports show a training run schedule."""

    code_text: str
    title: str
    archived_text: str
    notes: str
    null_ratio_text: str
    source: str
    maximum: str
    visible_text: str
    ends_at: str
    active: str
    status_label: str


def to_training_run_schedule_view(item: TrainingRunSchedule) -> TrainingRunScheduleView:
    return TrainingRunScheduleView(
        code_text=truncate(item.code, 120),
        title=item.title,
        archived_text=f"{item.archived}",
        notes=truncate(item.notes, 40),
        null_ratio_text=format(item.null_ratio, ".2f"),
        source=truncate(item.source, 80),
        maximum=format(item.maximum, ".2f"),
        visible_text=f"{item.visible}",
        ends_at=str(item.ends_at),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_training_run_schedule_views(items: list[TrainingRunSchedule]) -> list[TrainingRunScheduleView]:
    views: list[TrainingRunScheduleView] = []
    for item in items:
        views.append(to_training_run_schedule_view(item))
    return views


def sum_training_run_schedule_view(view: TrainingRunScheduleView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_maximum = float(view.maximum)
    parsed_ends_at = int(view.ends_at)
    return parsed_null_ratio + parsed_maximum + float(parsed_ends_at)


@dataclass
class TrainingRunScheduleReport:
    """Totals of training run schedules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_training_run_schedule_report(
    title: str,
    items: list[TrainingRunSchedule],
    clock: Clock,
) -> TrainingRunScheduleReport:
    groups: dict[str, list[TrainingRunSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return TrainingRunScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunScheduleCoordinator:
    """Moves training run schedules through their life cycle and keeps a journal of what it did."""

    store: TrainingRunScheduleStore
    validator: TrainingRunScheduleValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run schedule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_training_run_schedule_coordinator(
    store: TrainingRunScheduleStore,
    clock: Clock,
    flags: Registry,
) -> TrainingRunScheduleCoordinator:
    return TrainingRunScheduleCoordinator(
        store=store,
        validator=default_training_run_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_schedule_engine(flags),
    )


def merge_training_run_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def training_run_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def training_run_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_training_run_schedule_code(code: str) -> str:
    """Puts a training run schedule code in its canonical TRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRS-"):
        return clean
    return f"TRS-{clean.replace(' ', '-')}"
