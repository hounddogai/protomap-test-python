"""Export schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportScheduleStatus(StrEnum):
    """Where a export schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExportSchedule:
    """A export schedule. Its code is unique within a tenant."""

    code: str
    name: str
    maximum: float
    limit: int
    minimum: float
    status: ExportScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExportScheduleStatus) -> bool:
        match self.status:
            case ExportScheduleStatus.NEW:
                match next_:
                    case ExportScheduleStatus.QUEUED:
                        return True
                return False
            case ExportScheduleStatus.QUEUED:
                match next_:
                    case ExportScheduleStatus.RUNNING:
                        return True
                return False
            case ExportScheduleStatus.RUNNING:
                match next_:
                    case ExportScheduleStatus.DONE | ExportScheduleStatus.FAILED:
                        return True
                return False
            case ExportScheduleStatus.DONE:
                match next_:
                    case ExportScheduleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_load(self) -> float:
        return round(float(self.limit) - self.minimum, 2)

    def copy(self) -> ExportSchedule:
        return ExportSchedule(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            limit=self.limit,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_export_schedule(code: str, name: str) -> ExportSchedule:
    """Starts a export schedule in status new."""
    return ExportSchedule(code=code, name=name, maximum=0.0, limit=0, minimum=0.0, status=ExportScheduleStatus.NEW)


class ExportScheduleRule(Protocol):
    """A rule a export schedule must pass. Check returns its problems, or none."""

    def check(self, item: ExportSchedule) -> list[str]: ...


@dataclass
class ExportScheduleNameLengthRule:
    max_length: int

    def check(self, item: ExportSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportScheduleLimitRangeRule:
    min: int
    max: int

    def check(self, item: ExportSchedule) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ExportScheduleAllowedNameRule:
    allowed: list[str]

    def check(self, item: ExportSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class ExportScheduleValidator:
    """Runs every rule of a export schedule."""

    rules: list[ExportScheduleRule]

    def validate(self, item: ExportSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_schedule_validator() -> ExportScheduleValidator:
    return ExportScheduleValidator(
        rules=[ExportScheduleNameLengthRule(max_length=255), ExportScheduleLimitRangeRule(min=16, max=80), ExportScheduleAllowedNameRule(allowed=["rolling", "global", "adaptive"])],
    )


class ExportScheduleStore(Protocol):
    """Keeps export schedules by code."""

    def find(self, code: str) -> ExportSchedule | None: ...

    def save(self, item: ExportSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportSchedule]: ...


@dataclass
class MemoryExportScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportSchedule]
    order: list[str]

    def find(self, code: str) -> ExportSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportSchedule) -> None:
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

    def list(self) -> list[ExportSchedule]:
        out: list[ExportSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_schedule_store() -> ExportScheduleStore:
    return MemoryExportScheduleStore(items={}, order=[])


@dataclass
class CachedExportScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportScheduleStore
    entries: dict[str, ExportSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportSchedule]:
        return self.inner.list()


def new_cached_export_schedule_store(
    inner: MemoryExportScheduleStore,
    ttl: int,
    clock: Clock,
) -> ExportScheduleStore:
    return CachedExportScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportScheduleQuery:
    """Selects export schedules. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportSchedule]) -> list[ExportSchedule]:
        matched: list[ExportSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_schedules(store: ExportScheduleStore, query: ExportScheduleQuery) -> list[ExportSchedule]:
    return query.apply(store.list())


class ExportScheduleFactor(Protocol):
    """One step of the export schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportSchedule, value: float) -> float: ...


@dataclass
class FlaggedExportScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExportScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameExportScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ExportSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapExportScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentExportScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportScheduleEngine:
    """Runs the export schedule steps in order and keeps a trace of each."""

    steps: list[ExportScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportSchedule) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_schedule_engine(flags: Registry) -> ExportScheduleEngine:
    return ExportScheduleEngine(
        steps=[FlaggedExportScheduleAdjuster(flags=flags, flag="export-schedule-adaptive", percent=2.7), TieredExportScheduleAdjuster(bounds=[712.0, 2609.0, 3064.0], rates=[0.96, 0.84, 1.04]), NameExportScheduleAdjuster(factors={"central": 1.37, "online": 0.85, "west": 1.4}), CapExportScheduleAdjuster(cap=11891.0), PercentExportScheduleAdjuster(percent=-21.7)],
        trace=[],
        floor=3.6,
        ceiling=65605.8,
    )


@dataclass
class ExportScheduleView:
    """How screens and exports show a export schedule."""

    code: str
    name: str
    maximum: str
    limit_text: str
    minimum: str
    status_label: str


def to_export_schedule_view(item: ExportSchedule) -> ExportScheduleView:
    return ExportScheduleView(
        code=item.code,
        name=item.name,
        maximum=format(item.maximum, ".2f"),
        limit_text=str(item.limit),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_schedule_views(items: list[ExportSchedule]) -> list[ExportScheduleView]:
    views: list[ExportScheduleView] = []
    for item in items:
        views.append(to_export_schedule_view(item))
    return views


def sum_export_schedule_view(view: ExportScheduleView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_limit = int(view.limit_text)
    parsed_minimum = float(view.minimum)
    return parsed_maximum + float(parsed_limit) + parsed_minimum


@dataclass
class ExportScheduleReport:
    """Totals of export schedules by name."""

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


def build_export_schedule_report(title: str, items: list[ExportSchedule], clock: Clock) -> ExportScheduleReport:
    groups: dict[str, list[ExportSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExportSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ExportScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportScheduleWorkflow:
    """Moves export schedules through their life cycle and keeps a journal of what it did."""

    store: ExportScheduleStore
    validator: ExportScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ExportScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportScheduleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportScheduleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export schedule {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_export_schedule_workflow(
    store: ExportScheduleStore,
    clock: Clock,
    flags: Registry,
) -> ExportScheduleWorkflow:
    return ExportScheduleWorkflow(
        store=store,
        validator=default_export_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_export_schedule_engine(flags),
    )


def export_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5702.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5702.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_export_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
