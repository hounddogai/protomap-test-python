"""Pending measure schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingMeasureScheduleStatus(StrEnum):
    """Where a pending measure schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingMeasureSchedule:
    """One pending measure schedule, with what the planners need to act on it."""

    code: str
    title: str
    category: str
    limit: int
    region: str
    column: str
    reviewer: str
    ratio: float
    threshold: float
    batch_size: int
    priority: int
    status: PendingMeasureScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMeasureScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingMeasureScheduleStatus) -> bool:
        match self.status:
            case PendingMeasureScheduleStatus.OPEN:
                return next_ == PendingMeasureScheduleStatus.IN_REVIEW or next_ == PendingMeasureScheduleStatus.REOPENED
            case PendingMeasureScheduleStatus.IN_REVIEW:
                return next_ == PendingMeasureScheduleStatus.RESOLVED or next_ == PendingMeasureScheduleStatus.ARCHIVED
            case PendingMeasureScheduleStatus.RESOLVED:
                return next_ == PendingMeasureScheduleStatus.REOPENED
            case PendingMeasureScheduleStatus.REOPENED:
                return next_ == PendingMeasureScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingMeasureScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending measure schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending measure schedule'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.limit) - float(self.priority), 2)

    def copy(self) -> PendingMeasureSchedule:
        return PendingMeasureSchedule(
            code=self.code,
            title=self.title,
            category=self.category,
            limit=self.limit,
            region=self.region,
            column=self.column,
            reviewer=self.reviewer,
            ratio=self.ratio,
            threshold=self.threshold,
            batch_size=self.batch_size,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_measure_schedule(code: str, title: str) -> PendingMeasureSchedule:
    """Starts a pending measure schedule in status open."""
    return PendingMeasureSchedule(
        code=code,
        title=title,
        category="",
        limit=0,
        region="",
        column="",
        reviewer="",
        ratio=0.0,
        threshold=0.0,
        batch_size=0,
        priority=0,
        status=PendingMeasureScheduleStatus.OPEN,
    )


class PendingMeasureScheduleRule(Protocol):
    """A rule a pending measure schedule must pass. Check returns its problems, or none."""

    def check(self, item: PendingMeasureSchedule) -> list[str]: ...


@dataclass
class PendingMeasureScheduleRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingMeasureSchedule) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class PendingMeasureScheduleCodeLengthRule:
    max_length: int

    def check(self, item: PendingMeasureSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMeasureScheduleAllowedRegionRule:
    allowed: list[str]

    def check(self, item: PendingMeasureSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is not allowed"]
        return []


@dataclass
class PendingMeasureScheduleTitleLengthRule:
    max_length: int

    def check(self, item: PendingMeasureSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMeasureScheduleValidator:
    """Runs every rule of a pending measure schedule."""

    rules: list[PendingMeasureScheduleRule]

    def validate(self, item: PendingMeasureSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingMeasureSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMeasureSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_measure_schedule_validator() -> PendingMeasureScheduleValidator:
    return PendingMeasureScheduleValidator(
        rules=[PendingMeasureScheduleRatioRangeRule(min=0.5, max=4176.3), PendingMeasureScheduleCodeLengthRule(max_length=32), PendingMeasureScheduleAllowedRegionRule(allowed=["primary"]), PendingMeasureScheduleTitleLengthRule(max_length=16)],
    )


class PendingMeasureScheduleStore(Protocol):
    """Keeps pending measure schedules by code."""

    def find(self, code: str) -> PendingMeasureSchedule | None: ...

    def save(self, item: PendingMeasureSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMeasureSchedule]: ...


@dataclass
class MemoryPendingMeasureScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMeasureSchedule]
    order: list[str]

    def find(self, code: str) -> PendingMeasureSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMeasureSchedule) -> None:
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

    def list(self) -> list[PendingMeasureSchedule]:
        out: list[PendingMeasureSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_measure_schedule_store() -> PendingMeasureScheduleStore:
    return MemoryPendingMeasureScheduleStore(items={}, order=[])


@dataclass
class CachedPendingMeasureScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMeasureScheduleStore
    entries: dict[str, PendingMeasureSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMeasureSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMeasureSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMeasureSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMeasureSchedule]:
        return self.inner.list()


def new_cached_pending_measure_schedule_store(
    inner: MemoryPendingMeasureScheduleStore,
    ttl: int,
    clock: Clock,
) -> PendingMeasureScheduleStore:
    return CachedPendingMeasureScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMeasureScheduleQuery:
    """Selects pending measure schedules. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMeasureSchedule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMeasureSchedule]) -> list[PendingMeasureSchedule]:
        matched: list[PendingMeasureSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_measure_schedules(
    store: PendingMeasureScheduleStore,
    query: PendingMeasureScheduleQuery,
) -> list[PendingMeasureSchedule]:
    return query.apply(store.list())


class PendingMeasureScheduleModifier(Protocol):
    """One step of the pending measure schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingMeasureSchedule, value: float) -> float: ...


@dataclass
class PercentPendingMeasureScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingMeasureSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingMeasureScheduleBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: PendingMeasureSchedule, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumPendingMeasureScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingMeasureSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingMeasureScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingMeasureSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingMeasureScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingMeasureSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingMeasureScheduleEngine:
    """Runs the pending measure schedule steps in order and keeps a trace of each."""

    steps: list[PendingMeasureScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingMeasureSchedule) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[PendingMeasureSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_measure_schedule_engine() -> PendingMeasureScheduleEngine:
    return PendingMeasureScheduleEngine(
        steps=[PercentPendingMeasureScheduleAdjuster(percent=-11.9), PendingMeasureScheduleBatchSizeOffsetAdjuster(weight=0.88), MinimumPendingMeasureScheduleAdjuster(minimum=48.9), TieredPendingMeasureScheduleAdjuster(bounds=[4583.0, 4656.0, 5912.0], rates=[1.05, 0.82, 0.89]), CapPendingMeasureScheduleAdjuster(cap=48677.0)],
        trace=[],
        floor=3.5,
        ceiling=72721.6,
    )


@dataclass
class PendingMeasureScheduleView:
    """How screens and exports show a pending measure schedule."""

    code: str
    title: str
    category: str
    limit: str
    region: str
    column_text: str
    reviewer: str
    ratio: str
    threshold: str
    batch_size_text: str
    priority: str
    status_label: str


def to_pending_measure_schedule_view(item: PendingMeasureSchedule) -> PendingMeasureScheduleView:
    return PendingMeasureScheduleView(
        code=item.code,
        title=item.title,
        category=item.category,
        limit=str(item.limit),
        region=item.region,
        column_text=truncate(item.column, 120),
        reviewer=item.reviewer,
        ratio=format(item.ratio, ".2f"),
        threshold=format(item.threshold, ".2f"),
        batch_size_text=str(item.batch_size),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_pending_measure_schedule_views(items: list[PendingMeasureSchedule]) -> list[PendingMeasureScheduleView]:
    views: list[PendingMeasureScheduleView] = []
    for item in items:
        views.append(to_pending_measure_schedule_view(item))
    return views


def sum_pending_measure_schedule_view(view: PendingMeasureScheduleView) -> float:
    parsed_limit = int(view.limit)
    parsed_ratio = float(view.ratio)
    parsed_threshold = float(view.threshold)
    return float(parsed_limit) + parsed_ratio + parsed_threshold


@dataclass
class PendingMeasureScheduleReport:
    """Totals of pending measure schedules by category."""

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


def build_pending_measure_schedule_report(
    title: str,
    items: list[PendingMeasureSchedule],
    clock: Clock,
) -> PendingMeasureScheduleReport:
    groups: dict[str, list[PendingMeasureSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingMeasureSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return PendingMeasureScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingMeasureScheduleWorkflow:
    """Moves pending measure schedules through their life cycle and keeps a journal of what it did."""

    store: PendingMeasureScheduleStore
    validator: PendingMeasureScheduleValidator
    clock: Clock
    journal: list[str]
    engine: PendingMeasureScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending measure schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingMeasureScheduleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending measure schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingMeasureScheduleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending measure schedule {code} not found")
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


def new_pending_measure_schedule_workflow(
    store: PendingMeasureScheduleStore,
    clock: Clock,
) -> PendingMeasureScheduleWorkflow:
    return PendingMeasureScheduleWorkflow(
        store=store,
        validator=default_pending_measure_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_measure_schedule_engine(),
    )


def normalize_pending_measure_schedule_code(code: str) -> str:
    """Puts a pending measure schedule code in its canonical PMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMS-"):
        return clean
    return f"PMS-{clean.replace(' ', '-')}"


def pending_measure_schedule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_pending_measure_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-measure-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_measure_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78825.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78825.0:
            break
        spent += amount
        accepted += 1
    return accepted
