"""Weighted notebook schedules: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.claim.global_schedule_plan import GlobalSchedulePlan
from acme_data.domains.notebooks.schedule.claim.scheduled_schedule_target import scheduled_schedule_target_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedNotebookScheduleStatus(StrEnum):
    """Where a weighted notebook schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedNotebookSchedule:
    """A weighted notebook schedule. Its code is unique within a tenant."""

    code: str
    label: str
    updated_at: int
    drift: float
    row_count: int
    ceiling: float
    timezone: str
    status: WeightedNotebookScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedNotebookScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedNotebookScheduleStatus) -> bool:
        match self.status:
            case WeightedNotebookScheduleStatus.CREATED:
                match next_:
                    case WeightedNotebookScheduleStatus.PUBLISHED:
                        return True
                return False
            case WeightedNotebookScheduleStatus.VALIDATED:
                return next_ == WeightedNotebookScheduleStatus.PUBLISHED
            case WeightedNotebookScheduleStatus.PUBLISHED:
                return next_ == WeightedNotebookScheduleStatus.RETIRED
        return False

    def move_to(self, next_: WeightedNotebookScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted notebook schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.updated_at) - float(self.row_count), 2)

    def copy(self) -> WeightedNotebookSchedule:
        return WeightedNotebookSchedule(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            drift=self.drift,
            row_count=self.row_count,
            ceiling=self.ceiling,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_notebook_schedule(code: str, label: str) -> WeightedNotebookSchedule:
    """Starts a weighted notebook schedule in status created."""
    return WeightedNotebookSchedule(
        code=code,
        label=label,
        updated_at=0,
        drift=0.0,
        row_count=0,
        ceiling=0.0,
        timezone="",
        status=WeightedNotebookScheduleStatus.CREATED,
    )


class WeightedNotebookScheduleRule(Protocol):
    """A rule a weighted notebook schedule must pass. Check returns its problems, or none."""

    def check(self, item: WeightedNotebookSchedule) -> list[str]: ...


@dataclass
class WeightedNotebookScheduleCodeLengthRule:
    max_length: int

    def check(self, item: WeightedNotebookSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedNotebookScheduleRequiredCodeRule:
    message: str

    def check(self, item: WeightedNotebookSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedNotebookScheduleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: WeightedNotebookSchedule) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class WeightedNotebookScheduleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedNotebookSchedule) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedNotebookScheduleValidator:
    """Runs every rule of a weighted notebook schedule."""

    rules: list[WeightedNotebookScheduleRule]

    def validate(self, item: WeightedNotebookSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedNotebookSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedNotebookSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_notebook_schedule_validator() -> WeightedNotebookScheduleValidator:
    return WeightedNotebookScheduleValidator(
        rules=[WeightedNotebookScheduleCodeLengthRule(max_length=80), WeightedNotebookScheduleRequiredCodeRule(message="weighted notebook schedule needs a value"), WeightedNotebookScheduleCeilingRangeRule(min=1.8, max=1573.3), WeightedNotebookScheduleUpdatedAtRangeRule(min=1000, max=86400)],
    )


class WeightedNotebookScheduleStore(Protocol):
    """Keeps weighted notebook schedules by code."""

    def find(self, code: str) -> WeightedNotebookSchedule | None: ...

    def save(self, item: WeightedNotebookSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedNotebookSchedule]: ...


@dataclass
class MemoryWeightedNotebookScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedNotebookSchedule]
    order: list[str]

    def find(self, code: str) -> WeightedNotebookSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedNotebookSchedule) -> None:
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

    def list(self) -> list[WeightedNotebookSchedule]:
        out: list[WeightedNotebookSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_notebook_schedule_store() -> WeightedNotebookScheduleStore:
    return MemoryWeightedNotebookScheduleStore(items={}, order=[])


@dataclass
class CachedWeightedNotebookScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedNotebookScheduleStore
    entries: dict[str, WeightedNotebookSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedNotebookSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedNotebookSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedNotebookSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedNotebookSchedule]:
        return self.inner.list()


def new_cached_weighted_notebook_schedule_store(
    inner: MemoryWeightedNotebookScheduleStore,
    ttl: int,
    clock: Clock,
) -> WeightedNotebookScheduleStore:
    return CachedWeightedNotebookScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedNotebookScheduleQuery:
    """Selects weighted notebook schedules. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedNotebookSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedNotebookSchedule]) -> list[WeightedNotebookSchedule]:
        matched: list[WeightedNotebookSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_notebook_schedules(
    store: WeightedNotebookScheduleStore,
    query: WeightedNotebookScheduleQuery,
) -> list[WeightedNotebookSchedule]:
    return query.apply(store.list())


class WeightedNotebookScheduleStep(Protocol):
    """One step of the weighted notebook schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedNotebookSchedule, value: float) -> float: ...


@dataclass
class MinimumWeightedNotebookScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedNotebookSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWeightedNotebookScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedNotebookSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedNotebookScheduleCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: WeightedNotebookSchedule, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TieredWeightedNotebookScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedNotebookSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedNotebookScheduleEngine:
    """Runs the weighted notebook schedule steps in order and keeps a trace of each."""

    steps: list[WeightedNotebookScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedNotebookSchedule) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedNotebookSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_notebook_schedule_engine() -> WeightedNotebookScheduleEngine:
    return WeightedNotebookScheduleEngine(
        steps=[MinimumWeightedNotebookScheduleAdjuster(minimum=8.6), PercentWeightedNotebookScheduleAdjuster(percent=14.1), WeightedNotebookScheduleCeilingOffsetAdjuster(weight=0.2), TieredWeightedNotebookScheduleAdjuster(bounds=[939.0, 2084.0, 4199.0, 6198.0], rates=[0.85, 1.04, 0.97, 1.06])],
        trace=[],
        floor=4.8,
        ceiling=8421.7,
    )


@dataclass
class WeightedNotebookScheduleView:
    """How screens and exports show a weighted notebook schedule."""

    code: str
    label: str
    updated_at_text: str
    drift_text: str
    row_count: str
    ceiling: str
    timezone: str
    status_label: str


def to_weighted_notebook_schedule_view(item: WeightedNotebookSchedule) -> WeightedNotebookScheduleView:
    return WeightedNotebookScheduleView(
        code=item.code,
        label=truncate(item.label, 64),
        updated_at_text=str(item.updated_at),
        drift_text=format(item.drift, ".2f"),
        row_count=str(item.row_count),
        ceiling=format(item.ceiling, ".2f"),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_notebook_schedule_views(
    items: list[WeightedNotebookSchedule],
) -> list[WeightedNotebookScheduleView]:
    views: list[WeightedNotebookScheduleView] = []
    for item in items:
        views.append(to_weighted_notebook_schedule_view(item))
    return views


def sum_weighted_notebook_schedule_view(view: WeightedNotebookScheduleView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_drift = float(view.drift_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_updated_at) + parsed_drift + float(parsed_row_count)


@dataclass
class WeightedNotebookScheduleReport:
    """Totals of weighted notebook schedules by label."""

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


def build_weighted_notebook_schedule_report(
    title: str,
    items: list[WeightedNotebookSchedule],
    clock: Clock,
) -> WeightedNotebookScheduleReport:
    groups: dict[str, list[WeightedNotebookSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedNotebookSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return WeightedNotebookScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedNotebookScheduleService:
    """Moves weighted notebook schedules through their life cycle and keeps a journal of what it did."""

    store: WeightedNotebookScheduleStore
    validator: WeightedNotebookScheduleValidator
    clock: Clock
    journal: list[str]
    engine: WeightedNotebookScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted notebook schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedNotebookScheduleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted notebook schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedNotebookScheduleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted notebook schedule {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_notebook_schedule_service(
    store: WeightedNotebookScheduleStore,
    clock: Clock,
) -> WeightedNotebookScheduleService:
    return WeightedNotebookScheduleService(
        store=store,
        validator=default_weighted_notebook_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_notebook_schedule_engine(),
    )


def weighted_notebook_schedule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def weighted_notebook_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_global_schedule_plans_for_schedule(items: list[GlobalSchedulePlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_weighted_notebook_schedules_from_plan(items: list[GlobalSchedulePlan]) -> list[WeightedNotebookSchedule]:
    out: list[WeightedNotebookSchedule] = []
    for item in items:
        derived = new_weighted_notebook_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_weighted_notebook_schedule(item: WeightedNotebookSchedule) -> float:
    return scheduled_schedule_target_weight(4, True)
