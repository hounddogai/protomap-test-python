"""Schedule summaries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduleSummaryStatus(StrEnum):
    """Where a schedule summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduleSummary:
    """One schedule summary, with what the planners need to act on it."""

    code: str
    name: str
    attempts: int
    summary: str
    owner_team: str
    job_id: str
    status: ScheduleSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduleSummaryStatus) -> bool:
        match self.status:
            case ScheduleSummaryStatus.PLANNED:
                match next_:
                    case ScheduleSummaryStatus.SCHEDULED | ScheduleSummaryStatus.IN_PROGRESS:
                        return True
                return False
            case ScheduleSummaryStatus.SCHEDULED:
                match next_:
                    case ScheduleSummaryStatus.IN_PROGRESS | ScheduleSummaryStatus.CANCELLED:
                        return True
                return False
            case ScheduleSummaryStatus.IN_PROGRESS:
                return next_ == ScheduleSummaryStatus.COMPLETED or next_ == ScheduleSummaryStatus.CANCELLED
            case ScheduleSummaryStatus.COMPLETED:
                return next_ == ScheduleSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduleSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> ScheduleSummary:
        return ScheduleSummary(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            summary=self.summary,
            owner_team=self.owner_team,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_schedule_summary(code: str, name: str) -> ScheduleSummary:
    """Starts a schedule summary in status planned."""
    return ScheduleSummary(
        code=code,
        name=name,
        attempts=0,
        summary="",
        owner_team="",
        job_id="",
        status=ScheduleSummaryStatus.PLANNED,
    )


class ScheduleSummaryRule(Protocol):
    """A rule a schedule summary must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleSummary) -> list[str]: ...


@dataclass
class ScheduleSummaryCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleSummarySummaryLengthRule:
    max_length: int

    def check(self, item: ScheduleSummary) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleSummaryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleSummary) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ScheduleSummaryValidator:
    """Runs every rule of a schedule summary."""

    rules: list[ScheduleSummaryRule]

    def validate(self, item: ScheduleSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_summary_validator() -> ScheduleSummaryValidator:
    return ScheduleSummaryValidator(
        rules=[ScheduleSummaryCodeLengthRule(max_length=255), ScheduleSummarySummaryLengthRule(max_length=255), ScheduleSummaryAttemptsRangeRule(min=64, max=80)],
    )


class ScheduleSummaryStore(Protocol):
    """Keeps schedule summaries by code."""

    def find(self, code: str) -> ScheduleSummary | None: ...

    def save(self, item: ScheduleSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleSummary]: ...


@dataclass
class MemoryScheduleSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleSummary]
    order: list[str]

    def find(self, code: str) -> ScheduleSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleSummary) -> None:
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

    def list(self) -> list[ScheduleSummary]:
        out: list[ScheduleSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_summary_store() -> ScheduleSummaryStore:
    return MemoryScheduleSummaryStore(items={}, order=[])


@dataclass
class CachedScheduleSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleSummaryStore
    entries: dict[str, ScheduleSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleSummary]:
        return self.inner.list()


def new_cached_schedule_summary_store(
    inner: MemoryScheduleSummaryStore,
    ttl: int,
    clock: Clock,
) -> ScheduleSummaryStore:
    return CachedScheduleSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleSummaryQuery:
    """Selects schedule summaries. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleSummary) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleSummary]) -> list[ScheduleSummary]:
        matched: list[ScheduleSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_summaries(store: ScheduleSummaryStore, query: ScheduleSummaryQuery) -> list[ScheduleSummary]:
    return query.apply(store.list())


class ScheduleSummaryModifier(Protocol):
    """One step of the schedule summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleSummary, value: float) -> float: ...


@dataclass
class OwnerTeamScheduleSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ScheduleSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduleSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduleSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduleSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduleSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleSummaryEngine:
    """Runs the schedule summary steps in order and keeps a trace of each."""

    steps: list[ScheduleSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduleSummary) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduleSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schedule_summary_engine(flags: Registry) -> ScheduleSummaryEngine:
    return ScheduleSummaryEngine(
        steps=[OwnerTeamScheduleSummaryAdjuster(factors={"retail": 0.96, "central": 0.99, "east": 1.19}), RoundingScheduleSummaryAdjuster(step=0.25), FlaggedScheduleSummaryAdjuster(flags=flags, flag="schedule-summary-primary", percent=4.7), CapScheduleSummaryAdjuster(cap=2896.0)],
        trace=[],
        floor=2.8,
        ceiling=69429.4,
    )


@dataclass
class ScheduleSummaryWorkflow:
    """Moves schedule summaries through their life cycle and keeps a journal of what it did."""

    store: ScheduleSummaryStore
    validator: ScheduleSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule summary {code} not found")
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


def new_schedule_summary_workflow(
    store: ScheduleSummaryStore,
    clock: Clock,
    flags: Registry,
) -> ScheduleSummaryWorkflow:
    return ScheduleSummaryWorkflow(
        store=store,
        validator=default_schedule_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_summary_engine(flags),
    )


def schedule_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72547.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72547.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schedule_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
