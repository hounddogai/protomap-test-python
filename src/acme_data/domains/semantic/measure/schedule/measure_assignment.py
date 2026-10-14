"""Measure assignments: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.score.query_plan_metric import query_plan_metric_bucket
from acme_data.domains.semantic.query_plan.score.query_plan_preference import QueryPlanPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureAssignmentStatus(StrEnum):
    """Where a measure assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MeasureAssignment:
    """One measure assignment, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    budget: float
    checksum: str
    sample_rate: float
    column: str
    title: str
    model_id: str
    ends_at: int
    status: MeasureAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MeasureAssignmentStatus) -> bool:
        match self.status:
            case MeasureAssignmentStatus.OPEN:
                return next_ == MeasureAssignmentStatus.REOPENED or next_ == MeasureAssignmentStatus.ARCHIVED
            case MeasureAssignmentStatus.IN_REVIEW:
                match next_:
                    case MeasureAssignmentStatus.REOPENED:
                        return True
                return False
            case MeasureAssignmentStatus.RESOLVED:
                return next_ == MeasureAssignmentStatus.REOPENED
            case MeasureAssignmentStatus.REOPENED:
                return next_ == MeasureAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: MeasureAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'measure assignment'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.budget + float(self.ends_at), 2)

    def copy(self) -> MeasureAssignment:
        return MeasureAssignment(
            code=self.code,
            name=self.name,
            channel=self.channel,
            budget=self.budget,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            column=self.column,
            title=self.title,
            model_id=self.model_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_measure_assignment(code: str, name: str) -> MeasureAssignment:
    """Starts a measure assignment in status open."""
    return MeasureAssignment(
        code=code,
        name=name,
        channel="",
        budget=0.0,
        checksum="",
        sample_rate=0.0,
        column="",
        title="",
        model_id="",
        ends_at=0,
        status=MeasureAssignmentStatus.OPEN,
    )


class MeasureAssignmentRule(Protocol):
    """A rule a measure assignment must pass. Check returns its problems, or none."""

    def check(self, item: MeasureAssignment) -> list[str]: ...


@dataclass
class MeasureAssignmentRequiredChecksumRule:
    message: str

    def check(self, item: MeasureAssignment) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureAssignmentRequiredChannelRule:
    message: str

    def check(self, item: MeasureAssignment) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureAssignmentNameLengthRule:
    max_length: int

    def check(self, item: MeasureAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureAssignmentBudgetRangeRule:
    min: float
    max: float

    def check(self, item: MeasureAssignment) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class MeasureAssignmentValidator:
    """Runs every rule of a measure assignment."""

    rules: list[MeasureAssignmentRule]

    def validate(self, item: MeasureAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_assignment_validator() -> MeasureAssignmentValidator:
    return MeasureAssignmentValidator(
        rules=[MeasureAssignmentRequiredChecksumRule(message="measure assignment needs an entry"), MeasureAssignmentRequiredChannelRule(message="measure assignment needs this field"), MeasureAssignmentNameLengthRule(max_length=86400), MeasureAssignmentBudgetRangeRule(min=5.2, max=1428.5)],
    )


class MeasureAssignmentStore(Protocol):
    """Keeps measure assignments by code."""

    def find(self, code: str) -> MeasureAssignment | None: ...

    def save(self, item: MeasureAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureAssignment]: ...


@dataclass
class MemoryMeasureAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureAssignment]
    order: list[str]

    def find(self, code: str) -> MeasureAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureAssignment) -> None:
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

    def list(self) -> list[MeasureAssignment]:
        out: list[MeasureAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_assignment_store() -> MeasureAssignmentStore:
    return MemoryMeasureAssignmentStore(items={}, order=[])


@dataclass
class CachedMeasureAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureAssignmentStore
    entries: dict[str, MeasureAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureAssignment]:
        return self.inner.list()


def new_cached_measure_assignment_store(
    inner: MemoryMeasureAssignmentStore,
    ttl: int,
    clock: Clock,
) -> MeasureAssignmentStore:
    return CachedMeasureAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureAssignmentQuery:
    """Selects measure assignments. Empty fields match all."""

    channel: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureAssignment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureAssignment]) -> list[MeasureAssignment]:
        matched: list[MeasureAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_assignments(
    store: MeasureAssignmentStore,
    query: MeasureAssignmentQuery,
) -> list[MeasureAssignment]:
    return query.apply(store.list())


class MeasureAssignmentStep(Protocol):
    """One step of the measure assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureAssignment, value: float) -> float: ...


@dataclass
class MinimumMeasureAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredMeasureAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentMeasureAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MeasureAssignmentEngine:
    """Runs the measure assignment steps in order and keeps a trace of each."""

    steps: list[MeasureAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MeasureAssignment) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_measure_assignment_engine() -> MeasureAssignmentEngine:
    return MeasureAssignmentEngine(
        steps=[MinimumMeasureAssignmentAdjuster(minimum=30.0), TieredMeasureAssignmentAdjuster(bounds=[1054.0, 3024.0], rates=[1.0, 1.12]), PercentMeasureAssignmentAdjuster(percent=6.4)],
        trace=[],
        floor=4.6,
        ceiling=69758.4,
    )


@dataclass
class MeasureAssignmentReport:
    """Totals of measure assignments by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_measure_assignment_report(
    title: str,
    items: list[MeasureAssignment],
    clock: Clock,
) -> MeasureAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return MeasureAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureAssignmentService:
    """Moves measure assignments through their life cycle and keeps a journal of what it did."""

    store: MeasureAssignmentStore
    validator: MeasureAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: MeasureAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure assignment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_measure_assignment_service(store: MeasureAssignmentStore, clock: Clock) -> MeasureAssignmentService:
    return MeasureAssignmentService(
        store=store,
        validator=default_measure_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_assignment_engine(),
    )


def normalize_measure_assignment_code(code: str) -> str:
    """Puts a measure assignment code in its canonical MA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MA-"):
        return clean
    return f"MA-{clean.replace(' ', '-')}"


def measure_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def measure_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43501.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43501.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_query_plan_preferences_for_assignment(items: list[QueryPlanPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_measure_assignments_from_preference(items: list[QueryPlanPreference]) -> list[MeasureAssignment]:
    out: list[MeasureAssignment] = []
    for item in items:
        derived = new_measure_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_measure_assignment(item: MeasureAssignment) -> str:
    return query_plan_metric_bucket(item.projected_exposure())
