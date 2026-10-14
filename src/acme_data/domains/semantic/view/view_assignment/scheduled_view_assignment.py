"""Scheduled view assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledViewAssignmentStatus(StrEnum):
    """Where a scheduled view assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledViewAssignment:
    """The record of a scheduled view assignment and its current status."""

    code: str
    title: str
    timezone: str
    partition: str
    duration_minutes: int
    priority: int
    retries: int
    category: str
    tags: list[str]
    status: ScheduledViewAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledViewAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledViewAssignmentStatus) -> bool:
        match self.status:
            case ScheduledViewAssignmentStatus.PLANNED:
                match next_:
                    case ScheduledViewAssignmentStatus.IN_PROGRESS:
                        return True
                return False
            case ScheduledViewAssignmentStatus.SCHEDULED:
                return next_ == ScheduledViewAssignmentStatus.CANCELLED
            case ScheduledViewAssignmentStatus.IN_PROGRESS:
                match next_:
                    case ScheduledViewAssignmentStatus.COMPLETED | ScheduledViewAssignmentStatus.CANCELLED:
                        return True
                return False
            case ScheduledViewAssignmentStatus.COMPLETED:
                match next_:
                    case ScheduledViewAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledViewAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled view assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.retries) - float(self.duration_minutes), 2)

    def copy(self) -> ScheduledViewAssignment:
        return ScheduledViewAssignment(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            priority=self.priority,
            retries=self.retries,
            category=self.category,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_view_assignment(code: str, title: str) -> ScheduledViewAssignment:
    """Starts a scheduled view assignment in status planned."""
    return ScheduledViewAssignment(
        code=code,
        title=title,
        timezone="",
        partition="",
        duration_minutes=0,
        priority=0,
        retries=0,
        category="",
        tags=[],
        status=ScheduledViewAssignmentStatus.PLANNED,
    )


class ScheduledViewAssignmentRule(Protocol):
    """A rule a scheduled view assignment must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledViewAssignment) -> list[str]: ...


@dataclass
class ScheduledViewAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledViewAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledViewAssignmentRequiredTitleRule:
    message: str

    def check(self, item: ScheduledViewAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledViewAssignmentRequiredCodeRule:
    message: str

    def check(self, item: ScheduledViewAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledViewAssignmentTimezoneLengthRule:
    max_length: int

    def check(self, item: ScheduledViewAssignment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledViewAssignmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ScheduledViewAssignment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ScheduledViewAssignmentValidator:
    """Runs every rule of a scheduled view assignment."""

    rules: list[ScheduledViewAssignmentRule]

    def validate(self, item: ScheduledViewAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledViewAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledViewAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_view_assignment_validator() -> ScheduledViewAssignmentValidator:
    return ScheduledViewAssignmentValidator(
        rules=[ScheduledViewAssignmentCodeLengthRule(max_length=16), ScheduledViewAssignmentRequiredTitleRule(message="scheduled view assignment needs a value"), ScheduledViewAssignmentRequiredCodeRule(message="scheduled view assignment needs this field"), ScheduledViewAssignmentTimezoneLengthRule(max_length=64), ScheduledViewAssignmentTagsLimitRule(max_count=32, banned=[])],
    )


class ScheduledViewAssignmentStore(Protocol):
    """Keeps scheduled view assignments by code."""

    def find(self, code: str) -> ScheduledViewAssignment | None: ...

    def save(self, item: ScheduledViewAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledViewAssignment]: ...


@dataclass
class MemoryScheduledViewAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledViewAssignment]
    order: list[str]

    def find(self, code: str) -> ScheduledViewAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledViewAssignment) -> None:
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

    def list(self) -> list[ScheduledViewAssignment]:
        out: list[ScheduledViewAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_view_assignment_store() -> ScheduledViewAssignmentStore:
    return MemoryScheduledViewAssignmentStore(items={}, order=[])


@dataclass
class CachedScheduledViewAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledViewAssignmentStore
    entries: dict[str, ScheduledViewAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledViewAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledViewAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledViewAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledViewAssignment]:
        return self.inner.list()


def new_cached_scheduled_view_assignment_store(
    inner: MemoryScheduledViewAssignmentStore,
    ttl: int,
    clock: Clock,
) -> ScheduledViewAssignmentStore:
    return CachedScheduledViewAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledViewAssignmentQuery:
    """Selects scheduled view assignments. Empty fields match all."""

    category: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledViewAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledViewAssignment]) -> list[ScheduledViewAssignment]:
        matched: list[ScheduledViewAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_view_assignments(
    store: ScheduledViewAssignmentStore,
    query: ScheduledViewAssignmentQuery,
) -> list[ScheduledViewAssignment]:
    return query.apply(store.list())


class ScheduledViewAssignmentAdjuster(Protocol):
    """One step of the scheduled view assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledViewAssignment, value: float) -> float: ...


@dataclass
class PercentScheduledViewAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledViewAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryScheduledViewAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ScheduledViewAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledViewAssignmentDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ScheduledViewAssignment, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class ScheduledViewAssignmentEngine:
    """Runs the scheduled view assignment steps in order and keeps a trace of each."""

    steps: list[ScheduledViewAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledViewAssignment) -> float:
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

    def evaluate_all(self, items: list[ScheduledViewAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_view_assignment_engine() -> ScheduledViewAssignmentEngine:
    return ScheduledViewAssignmentEngine(
        steps=[PercentScheduledViewAssignmentAdjuster(percent=16.1), CategoryScheduledViewAssignmentAdjuster(factors={"central": 0.88, "east": 0.96}), ScheduledViewAssignmentDurationMinutesOffsetAdjuster(weight=0.4)],
        trace=[],
        floor=1.7,
        ceiling=94934.7,
    )


@dataclass
class ScheduledViewAssignmentView:
    """How screens and exports show a scheduled view assignment."""

    code_text: str
    title: str
    timezone_text: str
    partition_text: str
    duration_minutes: str
    priority: str
    retries_text: str
    category: str
    status_label: str


def to_scheduled_view_assignment_view(item: ScheduledViewAssignment) -> ScheduledViewAssignmentView:
    return ScheduledViewAssignmentView(
        code_text=item.code,
        title=truncate(item.title, 120),
        timezone_text=truncate(item.timezone, 80),
        partition_text=item.partition,
        duration_minutes=str(item.duration_minutes),
        priority=str(item.priority),
        retries_text=str(item.retries),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_view_assignment_views(items: list[ScheduledViewAssignment]) -> list[ScheduledViewAssignmentView]:
    views: list[ScheduledViewAssignmentView] = []
    for item in items:
        views.append(to_scheduled_view_assignment_view(item))
    return views


def sum_scheduled_view_assignment_view(view: ScheduledViewAssignmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_priority = int(view.priority)
    parsed_retries = int(view.retries_text)
    return float(parsed_duration_minutes) + float(parsed_priority) + float(parsed_retries)


@dataclass
class ScheduledViewAssignmentReport:
    """Totals of scheduled view assignments by category."""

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


def build_scheduled_view_assignment_report(
    title: str,
    items: list[ScheduledViewAssignment],
    clock: Clock,
) -> ScheduledViewAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledViewAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledViewAssignmentService:
    """Moves scheduled view assignments through their life cycle and keeps a journal of what it did."""

    store: ScheduledViewAssignmentStore
    validator: ScheduledViewAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledViewAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled view assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledViewAssignmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled view assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledViewAssignmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled view assignment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_view_assignment_service(
    store: ScheduledViewAssignmentStore,
    clock: Clock,
) -> ScheduledViewAssignmentService:
    return ScheduledViewAssignmentService(
        store=store,
        validator=default_scheduled_view_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_view_assignment_engine(),
    )


def scheduled_view_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_view_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98304.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98304.0:
            break
        spent += amount
        accepted += 1
    return accepted
