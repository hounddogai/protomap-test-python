"""Experiment schedules: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.allocation.global_exposure_group import (
    GlobalExposureGroup,
    classify_global_exposure_group,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExperimentScheduleStatus(StrEnum):
    """Where a experiment schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentSchedule:
    """A experiment schedule. Its code is unique within a tenant."""

    code: str
    label: str
    updated_at: int
    visible: bool
    description: str
    weight: float
    summary: str
    score: float
    status: ExperimentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentScheduleStatus) -> bool:
        match self.status:
            case ExperimentScheduleStatus.PLANNED:
                return next_ == ExperimentScheduleStatus.IN_PROGRESS or next_ == ExperimentScheduleStatus.CANCELLED
            case ExperimentScheduleStatus.SCHEDULED:
                match next_:
                    case ExperimentScheduleStatus.IN_PROGRESS:
                        return True
                return False
            case ExperimentScheduleStatus.IN_PROGRESS:
                match next_:
                    case ExperimentScheduleStatus.COMPLETED:
                        return True
                return False
            case ExperimentScheduleStatus.COMPLETED:
                return next_ == ExperimentScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: ExperimentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(self.weight + self.score, 2)

    def copy(self) -> ExperimentSchedule:
        return ExperimentSchedule(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            visible=self.visible,
            description=self.description,
            weight=self.weight,
            summary=self.summary,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_experiment_schedule(code: str, label: str) -> ExperimentSchedule:
    """Starts a experiment schedule in status planned."""
    return ExperimentSchedule(
        code=code,
        label=label,
        updated_at=0,
        visible=False,
        description="",
        weight=0.0,
        summary="",
        score=0.0,
        status=ExperimentScheduleStatus.PLANNED,
    )


class ExperimentScheduleRule(Protocol):
    """A rule a experiment schedule must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentSchedule) -> list[str]: ...


@dataclass
class ExperimentScheduleRequiredSummaryRule:
    message: str

    def check(self, item: ExperimentSchedule) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentScheduleRequiredDescriptionRule:
    message: str

    def check(self, item: ExperimentSchedule) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentScheduleCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentScheduleCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentScheduleRequiredLabelRule:
    message: str

    def check(self, item: ExperimentSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentScheduleValidator:
    """Runs every rule of a experiment schedule."""

    rules: list[ExperimentScheduleRule]

    def validate(self, item: ExperimentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_schedule_validator() -> ExperimentScheduleValidator:
    return ExperimentScheduleValidator(
        rules=[ExperimentScheduleRequiredSummaryRule(message="experiment schedule needs a value"), ExperimentScheduleRequiredDescriptionRule(message="experiment schedule needs an entry"), ExperimentScheduleCodePrefixRule(prefix="OPS"), ExperimentScheduleCodeLengthRule(max_length=255), ExperimentScheduleRequiredLabelRule(message="experiment schedule needs a value")],
    )


class ExperimentScheduleStore(Protocol):
    """Keeps experiment schedules by code."""

    def find(self, code: str) -> ExperimentSchedule | None: ...

    def save(self, item: ExperimentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentSchedule]: ...


@dataclass
class MemoryExperimentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentSchedule]
    order: list[str]

    def find(self, code: str) -> ExperimentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentSchedule) -> None:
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

    def list(self) -> list[ExperimentSchedule]:
        out: list[ExperimentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_schedule_store() -> ExperimentScheduleStore:
    return MemoryExperimentScheduleStore(items={}, order=[])


@dataclass
class CachedExperimentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentScheduleStore
    entries: dict[str, ExperimentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentSchedule]:
        return self.inner.list()


def new_cached_experiment_schedule_store(
    inner: MemoryExperimentScheduleStore,
    ttl: int,
    clock: Clock,
) -> ExperimentScheduleStore:
    return CachedExperimentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExperimentScheduleQuery:
    """Selects experiment schedules. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentSchedule]) -> list[ExperimentSchedule]:
        matched: list[ExperimentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_schedules(
    store: ExperimentScheduleStore,
    query: ExperimentScheduleQuery,
) -> list[ExperimentSchedule]:
    return query.apply(store.list())


class ExperimentScheduleFactor(Protocol):
    """One step of the experiment schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentSchedule, value: float) -> float: ...


@dataclass
class RoundingExperimentScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExperimentScheduleWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: ExperimentSchedule, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredExperimentScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelExperimentScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExperimentSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExperimentScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExperimentSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentScheduleEngine:
    """Runs the experiment schedule steps in order and keeps a trace of each."""

    steps: list[ExperimentScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExperimentSchedule) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ExperimentSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_experiment_schedule_engine(flags: Registry) -> ExperimentScheduleEngine:
    return ExperimentScheduleEngine(
        steps=[RoundingExperimentScheduleAdjuster(step=0.1), ExperimentScheduleWeightOffsetAdjuster(weight=0.8), TieredExperimentScheduleAdjuster(bounds=[113.0, 2391.0, 2416.0, 3206.0], rates=[0.82, 1.09, 1.11, 1.11]), LabelExperimentScheduleAdjuster(factors={"retail": 1.15, "central": 1.1, "north": 0.77}), FlaggedExperimentScheduleAdjuster(flags=flags, flag="experiment-schedule-fallback", percent=7.0)],
        trace=[],
        floor=1.4,
        ceiling=55861.7,
    )


@dataclass
class ExperimentScheduleView:
    """How screens and exports show a experiment schedule."""

    code: str
    label_text: str
    updated_at: str
    visible: str
    description: str
    weight: str
    summary: str
    score: str
    status_label: str


def to_experiment_schedule_view(item: ExperimentSchedule) -> ExperimentScheduleView:
    return ExperimentScheduleView(
        code=item.code,
        label_text=item.label,
        updated_at=str(item.updated_at),
        visible=f"{item.visible}",
        description=item.description,
        weight=format(item.weight, ".2f"),
        summary=truncate(item.summary, 120),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_schedule_views(items: list[ExperimentSchedule]) -> list[ExperimentScheduleView]:
    views: list[ExperimentScheduleView] = []
    for item in items:
        views.append(to_experiment_schedule_view(item))
    return views


def sum_experiment_schedule_view(view: ExperimentScheduleView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_weight = float(view.weight)
    parsed_score = float(view.score)
    return float(parsed_updated_at) + parsed_weight + parsed_score


@dataclass
class ExperimentScheduleReport:
    """Totals of experiment schedules by label."""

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


def build_experiment_schedule_report(
    title: str,
    items: list[ExperimentSchedule],
    clock: Clock,
) -> ExperimentScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ExperimentScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentScheduleWorkflow:
    """Moves experiment schedules through their life cycle and keeps a journal of what it did."""

    store: ExperimentScheduleStore
    validator: ExperimentScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment schedule {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_experiment_schedule_workflow(
    store: ExperimentScheduleStore,
    clock: Clock,
    flags: Registry,
) -> ExperimentScheduleWorkflow:
    return ExperimentScheduleWorkflow(
        store=store,
        validator=default_experiment_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_schedule_engine(flags),
    )


def probe_experiment_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_experiment_schedule(score: float) -> str:
    """Names the band a experiment schedule score falls in."""
    if score < 8.6:
        return "medium"
    if score < 57.6:
        return "elevated"
    if score < 65.6:
        return "minimal"
    if score < 79.1:
        return "ok"
    return "low"


def experiment_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_global_exposure_groups_for_schedule(items: list[GlobalExposureGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_experiment_schedules_from_group(items: list[GlobalExposureGroup]) -> list[ExperimentSchedule]:
    out: list[ExperimentSchedule] = []
    for item in items:
        derived = new_experiment_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_experiment_schedule(item: ExperimentSchedule) -> str:
    return classify_global_exposure_group(item.adjusted_value())
