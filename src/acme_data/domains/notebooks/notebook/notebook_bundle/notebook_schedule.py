"""Notebook schedules: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_score.parameter_profile import (
    ParameterProfile,
    parameter_profile_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class NotebookScheduleStatus(StrEnum):
    """Where a notebook schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookSchedule:
    """One notebook schedule, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    created_at: int
    cost: float
    minimum: float
    status: NotebookScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookScheduleStatus) -> bool:
        match self.status:
            case NotebookScheduleStatus.PROPOSED:
                return next_ == NotebookScheduleStatus.APPROVED
            case NotebookScheduleStatus.APPROVED:
                return next_ == NotebookScheduleStatus.REJECTED or next_ == NotebookScheduleStatus.WITHDRAWN
            case NotebookScheduleStatus.REJECTED:
                return next_ == NotebookScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: NotebookScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(float(self.created_at) * self.minimum, 2)

    def copy(self) -> NotebookSchedule:
        return NotebookSchedule(
            code=self.code,
            title=self.title,
            label=self.label,
            created_at=self.created_at,
            cost=self.cost,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_schedule(code: str, title: str) -> NotebookSchedule:
    """Starts a notebook schedule in status proposed."""
    return NotebookSchedule(
        code=code,
        title=title,
        label="",
        created_at=0,
        cost=0.0,
        minimum=0.0,
        status=NotebookScheduleStatus.PROPOSED,
    )


class NotebookScheduleRule(Protocol):
    """A rule a notebook schedule must pass. Check returns its problems, or none."""

    def check(self, item: NotebookSchedule) -> list[str]: ...


@dataclass
class NotebookScheduleCostRangeRule:
    min: float
    max: float

    def check(self, item: NotebookSchedule) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookScheduleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: NotebookSchedule) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class NotebookScheduleRequiredCodeRule:
    message: str

    def check(self, item: NotebookSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class NotebookScheduleCodeLengthRule:
    max_length: int

    def check(self, item: NotebookSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookScheduleCodePrefixRule:
    prefix: str

    def check(self, item: NotebookSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookScheduleValidator:
    """Runs every rule of a notebook schedule."""

    rules: list[NotebookScheduleRule]

    def validate(self, item: NotebookSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_schedule_validator() -> NotebookScheduleValidator:
    return NotebookScheduleValidator(
        rules=[NotebookScheduleCostRangeRule(min=1.9, max=2572.9), NotebookScheduleCreatedAtRangeRule(min=80, max=86400), NotebookScheduleRequiredCodeRule(message="notebook schedule needs this field"), NotebookScheduleAllowedCodeRule(allowed=[]), NotebookScheduleCodeLengthRule(max_length=80), NotebookScheduleCodePrefixRule(prefix="REF")],
    )


class NotebookScheduleStore(Protocol):
    """Keeps notebook schedules by code."""

    def find(self, code: str) -> NotebookSchedule | None: ...

    def save(self, item: NotebookSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookSchedule]: ...


@dataclass
class MemoryNotebookScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookSchedule]
    order: list[str]

    def find(self, code: str) -> NotebookSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookSchedule) -> None:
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

    def list(self) -> list[NotebookSchedule]:
        out: list[NotebookSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_schedule_store() -> NotebookScheduleStore:
    return MemoryNotebookScheduleStore(items={}, order=[])


@dataclass
class CachedNotebookScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookScheduleStore
    entries: dict[str, NotebookSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookSchedule]:
        return self.inner.list()


def new_cached_notebook_schedule_store(
    inner: MemoryNotebookScheduleStore,
    ttl: int,
    clock: Clock,
) -> NotebookScheduleStore:
    return CachedNotebookScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookScheduleQuery:
    """Selects notebook schedules. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookSchedule]) -> list[NotebookSchedule]:
        matched: list[NotebookSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_schedules(store: NotebookScheduleStore, query: NotebookScheduleQuery) -> list[NotebookSchedule]:
    return query.apply(store.list())


class NotebookScheduleStep(Protocol):
    """One step of the notebook schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookSchedule, value: float) -> float: ...


@dataclass
class NotebookScheduleCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: NotebookSchedule, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class MinimumNotebookScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentNotebookScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredNotebookScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookScheduleEngine:
    """Runs the notebook schedule steps in order and keeps a trace of each."""

    steps: list[NotebookScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookSchedule) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_schedule_engine() -> NotebookScheduleEngine:
    return NotebookScheduleEngine(
        steps=[NotebookScheduleCreatedAtOffsetAdjuster(weight=1.41), MinimumNotebookScheduleAdjuster(minimum=11.3), PercentNotebookScheduleAdjuster(percent=-6.6), TieredNotebookScheduleAdjuster(bounds=[7614.0, 9284.0], rates=[0.98, 1.07])],
        trace=[],
        floor=1.2,
        ceiling=96393.9,
    )


@dataclass
class NotebookScheduleWorkflow:
    """Moves notebook schedules through their life cycle and keeps a journal of what it did."""

    store: NotebookScheduleStore
    validator: NotebookScheduleValidator
    clock: Clock
    journal: list[str]
    engine: NotebookScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook schedule {code} not found")
        result = self.engine.price(item)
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


def new_notebook_schedule_workflow(store: NotebookScheduleStore, clock: Clock) -> NotebookScheduleWorkflow:
    return NotebookScheduleWorkflow(
        store=store,
        validator=default_notebook_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_schedule_engine(),
    )


def classify_notebook_schedule(score: float) -> str:
    """Names the band a notebook schedule score falls in."""
    if score < 2.3:
        return "minimal"
    if score < 45.6:
        return "medium"
    return "high"


def notebook_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_notebook_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_parameter_profiles_for_schedule(items: list[ParameterProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_notebook_schedules_from_profile(items: list[ParameterProfile]) -> list[NotebookSchedule]:
    out: list[NotebookSchedule] = []
    for item in items:
        derived = new_notebook_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def classify_notebook_schedule_extra(item: NotebookSchedule) -> float:
    return parameter_profile_weight(5, True)
