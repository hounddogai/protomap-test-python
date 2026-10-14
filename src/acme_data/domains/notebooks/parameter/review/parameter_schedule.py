"""Parameter schedules: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.baseline.manual_notebook_plan import manual_notebook_plan_weight
from acme_data.domains.notebooks.notebook.baseline.notebook_window import NotebookWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterScheduleStatus(StrEnum):
    """Where a parameter schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ParameterSchedule:
    """One parameter schedule, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    accuracy: float
    capacity: int
    created_at: int
    sample_rate: float
    country: str
    segment: str
    minimum: float
    status: ParameterScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ParameterScheduleStatus) -> bool:
        match self.status:
            case ParameterScheduleStatus.PLANNED:
                return next_ == ParameterScheduleStatus.COMPLETED
            case ParameterScheduleStatus.SCHEDULED:
                match next_:
                    case ParameterScheduleStatus.CANCELLED:
                        return True
                return False
            case ParameterScheduleStatus.IN_PROGRESS:
                match next_:
                    case ParameterScheduleStatus.CANCELLED:
                        return True
                return False
            case ParameterScheduleStatus.COMPLETED:
                match next_:
                    case ParameterScheduleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(self.floor_value * float(self.created_at), 2)

    def copy(self) -> ParameterSchedule:
        return ParameterSchedule(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            capacity=self.capacity,
            created_at=self.created_at,
            sample_rate=self.sample_rate,
            country=self.country,
            segment=self.segment,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_parameter_schedule(code: str, title: str) -> ParameterSchedule:
    """Starts a parameter schedule in status planned."""
    return ParameterSchedule(
        code=code,
        title=title,
        floor_value=0.0,
        accuracy=0.0,
        capacity=0,
        created_at=0,
        sample_rate=0.0,
        country="",
        segment="",
        minimum=0.0,
        status=ParameterScheduleStatus.PLANNED,
    )


class ParameterScheduleRule(Protocol):
    """A rule a parameter schedule must pass. Check returns its problems, or none."""

    def check(self, item: ParameterSchedule) -> list[str]: ...


@dataclass
class ParameterScheduleRequiredTitleRule:
    message: str

    def check(self, item: ParameterSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterScheduleRequiredCodeRule:
    message: str

    def check(self, item: ParameterSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterScheduleCodeLengthRule:
    max_length: int

    def check(self, item: ParameterSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterScheduleValidator:
    """Runs every rule of a parameter schedule."""

    rules: list[ParameterScheduleRule]

    def validate(self, item: ParameterSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_schedule_validator() -> ParameterScheduleValidator:
    return ParameterScheduleValidator(
        rules=[ParameterScheduleRequiredTitleRule(message="parameter schedule needs a value"), ParameterScheduleRequiredCodeRule(message="parameter schedule needs this field"), ParameterScheduleCodeLengthRule(max_length=86400)],
    )


class ParameterScheduleStore(Protocol):
    """Keeps parameter schedules by code."""

    def find(self, code: str) -> ParameterSchedule | None: ...

    def save(self, item: ParameterSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterSchedule]: ...


@dataclass
class MemoryParameterScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterSchedule]
    order: list[str]

    def find(self, code: str) -> ParameterSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterSchedule) -> None:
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

    def list(self) -> list[ParameterSchedule]:
        out: list[ParameterSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_schedule_store() -> ParameterScheduleStore:
    return MemoryParameterScheduleStore(items={}, order=[])


@dataclass
class CachedParameterScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterScheduleStore
    entries: dict[str, ParameterSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterSchedule]:
        return self.inner.list()


def new_cached_parameter_schedule_store(
    inner: MemoryParameterScheduleStore,
    ttl: int,
    clock: Clock,
) -> ParameterScheduleStore:
    return CachedParameterScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterScheduleQuery:
    """Selects parameter schedules. Empty fields match all."""

    country: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterSchedule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterSchedule]) -> list[ParameterSchedule]:
        matched: list[ParameterSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_schedules(
    store: ParameterScheduleStore,
    query: ParameterScheduleQuery,
) -> list[ParameterSchedule]:
    return query.apply(store.list())


class ParameterScheduleFactor(Protocol):
    """One step of the parameter schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterSchedule, value: float) -> float: ...


@dataclass
class ParameterScheduleAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: ParameterSchedule, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingParameterScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryParameterScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ParameterSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedParameterScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterScheduleEngine:
    """Runs the parameter schedule steps in order and keeps a trace of each."""

    steps: list[ParameterScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ParameterSchedule) -> float:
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

    def evaluate_all(self, items: list[ParameterSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_parameter_schedule_engine(flags: Registry) -> ParameterScheduleEngine:
    return ParameterScheduleEngine(
        steps=[ParameterScheduleAccuracyOffsetAdjuster(weight=0.91), RoundingParameterScheduleAdjuster(step=0.25), CountryParameterScheduleAdjuster(factors={"online": 1.21}), FlaggedParameterScheduleAdjuster(flags=flags, flag="parameter-schedule-rolling", percent=3.8)],
        trace=[],
        floor=0.2,
        ceiling=11737.3,
    )


@dataclass
class ParameterScheduleView:
    """How screens and exports show a parameter schedule."""

    code: str
    title: str
    floor_value: str
    accuracy: str
    capacity: str
    created_at: str
    sample_rate: str
    country_text: str
    segment_text: str
    minimum_text: str
    status_label: str


def to_parameter_schedule_view(item: ParameterSchedule) -> ParameterScheduleView:
    return ParameterScheduleView(
        code=item.code,
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        capacity=str(item.capacity),
        created_at=str(item.created_at),
        sample_rate=format(item.sample_rate, ".2f"),
        country_text=item.country,
        segment_text=truncate(item.segment, 120),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_schedule_views(items: list[ParameterSchedule]) -> list[ParameterScheduleView]:
    views: list[ParameterScheduleView] = []
    for item in items:
        views.append(to_parameter_schedule_view(item))
    return views


def sum_parameter_schedule_view(view: ParameterScheduleView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_accuracy = float(view.accuracy)
    parsed_capacity = int(view.capacity)
    return parsed_floor_value + parsed_accuracy + float(parsed_capacity)


@dataclass
class ParameterScheduleReport:
    """Totals of parameter schedules by country."""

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


def build_parameter_schedule_report(
    title: str,
    items: list[ParameterSchedule],
    clock: Clock,
) -> ParameterScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return ParameterScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterScheduleManager:
    """Moves parameter schedules through their life cycle and keeps a journal of what it did."""

    store: ParameterScheduleStore
    validator: ParameterScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ParameterScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter schedule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_parameter_schedule_manager(
    store: ParameterScheduleStore,
    clock: Clock,
    flags: Registry,
) -> ParameterScheduleManager:
    return ParameterScheduleManager(
        store=store,
        validator=default_parameter_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_schedule_engine(flags),
    )


def parameter_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_parameter_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_notebook_windows_for_schedule(items: list[NotebookWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_parameter_schedules_from_window(items: list[NotebookWindow]) -> list[ParameterSchedule]:
    out: list[ParameterSchedule] = []
    for item in items:
        derived = new_parameter_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_parameter_schedule(item: ParameterSchedule) -> float:
    return manual_notebook_plan_weight(7, True)
