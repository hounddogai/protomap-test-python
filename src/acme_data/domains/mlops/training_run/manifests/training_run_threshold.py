"""Training run thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunThresholdStatus(StrEnum):
    """Where a training run threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TrainingRunThreshold:
    """A training run threshold. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    budget: float
    contact_email: str
    notes: str
    status: TrainingRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunThresholdStatus) -> bool:
        match self.status:
            case TrainingRunThresholdStatus.PLANNED:
                match next_:
                    case TrainingRunThresholdStatus.COMPLETED | TrainingRunThresholdStatus.CANCELLED:
                        return True
                return False
            case TrainingRunThresholdStatus.SCHEDULED:
                match next_:
                    case TrainingRunThresholdStatus.COMPLETED:
                        return True
                return False
            case TrainingRunThresholdStatus.IN_PROGRESS:
                match next_:
                    case TrainingRunThresholdStatus.CANCELLED:
                        return True
                return False
            case TrainingRunThresholdStatus.COMPLETED:
                match next_:
                    case TrainingRunThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> TrainingRunThreshold:
        return TrainingRunThreshold(
            code=self.code,
            title=self.title,
            summary=self.summary,
            budget=self.budget,
            contact_email=self.contact_email,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_training_run_threshold(code: str, title: str) -> TrainingRunThreshold:
    """Starts a training run threshold in status planned."""
    return TrainingRunThreshold(
        code=code,
        title=title,
        summary="",
        budget=0.0,
        contact_email="",
        notes="",
        status=TrainingRunThresholdStatus.PLANNED,
    )


class TrainingRunThresholdRule(Protocol):
    """A rule a training run threshold must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunThreshold) -> list[str]: ...


@dataclass
class TrainingRunThresholdTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunThresholdBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunThreshold) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunThresholdCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunThresholdRequiredSummaryRule:
    message: str

    def check(self, item: TrainingRunThreshold) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunThresholdCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunThresholdRequiredTitleRule:
    message: str

    def check(self, item: TrainingRunThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunThresholdValidator:
    """Runs every rule of a training run threshold."""

    rules: list[TrainingRunThresholdRule]

    def validate(self, item: TrainingRunThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_threshold_validator() -> TrainingRunThresholdValidator:
    return TrainingRunThresholdValidator(
        rules=[TrainingRunThresholdTitleLengthRule(max_length=3600), TrainingRunThresholdBudgetRangeRule(min=6.0, max=1634.3), TrainingRunThresholdCodeLengthRule(max_length=16), TrainingRunThresholdRequiredSummaryRule(message="training run threshold needs a value"), TrainingRunThresholdCodePrefixRule(prefix="OPS"), TrainingRunThresholdRequiredTitleRule(message="training run threshold needs an entry")],
    )


class TrainingRunThresholdStore(Protocol):
    """Keeps training run thresholds by code."""

    def find(self, code: str) -> TrainingRunThreshold | None: ...

    def save(self, item: TrainingRunThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunThreshold]: ...


@dataclass
class MemoryTrainingRunThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunThreshold]
    order: list[str]

    def find(self, code: str) -> TrainingRunThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunThreshold) -> None:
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

    def list(self) -> list[TrainingRunThreshold]:
        out: list[TrainingRunThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_threshold_store() -> TrainingRunThresholdStore:
    return MemoryTrainingRunThresholdStore(items={}, order=[])


@dataclass
class CachedTrainingRunThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunThresholdStore
    entries: dict[str, TrainingRunThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunThreshold]:
        return self.inner.list()


def new_cached_training_run_threshold_store(
    inner: MemoryTrainingRunThresholdStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunThresholdStore:
    return CachedTrainingRunThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunThresholdQuery:
    """Selects training run thresholds. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunThreshold]) -> list[TrainingRunThreshold]:
        matched: list[TrainingRunThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_thresholds(
    store: TrainingRunThresholdStore,
    query: TrainingRunThresholdQuery,
) -> list[TrainingRunThreshold]:
    return query.apply(store.list())


class TrainingRunThresholdModifier(Protocol):
    """One step of the training run threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunThreshold, value: float) -> float: ...


@dataclass
class RoundingTrainingRunThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTrainingRunThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTrainingRunThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTrainingRunThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTrainingRunThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TrainingRunThresholdEngine:
    """Runs the training run threshold steps in order and keeps a trace of each."""

    steps: list[TrainingRunThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TrainingRunThreshold) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_training_run_threshold_engine() -> TrainingRunThresholdEngine:
    return TrainingRunThresholdEngine(
        steps=[RoundingTrainingRunThresholdAdjuster(step=5.0), CapTrainingRunThresholdAdjuster(cap=13233.0), TieredTrainingRunThresholdAdjuster(bounds=[4998.0, 7144.0], rates=[0.86, 0.98]), PercentTrainingRunThresholdAdjuster(percent=-16.8), MinimumTrainingRunThresholdAdjuster(minimum=43.0)],
        trace=[],
        floor=4.6,
        ceiling=46389.5,
    )


@dataclass
class TrainingRunThresholdView:
    """How screens and exports show a training run threshold."""

    code: str
    title_text: str
    summary: str
    budget: str
    contact_email: str
    notes_text: str
    status_label: str


def to_training_run_threshold_view(item: TrainingRunThreshold) -> TrainingRunThresholdView:
    return TrainingRunThresholdView(
        code=item.code,
        title_text=item.title,
        summary=item.summary,
        budget=format(item.budget, ".2f"),
        contact_email=item.contact_email,
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_training_run_threshold_views(items: list[TrainingRunThreshold]) -> list[TrainingRunThresholdView]:
    views: list[TrainingRunThresholdView] = []
    for item in items:
        views.append(to_training_run_threshold_view(item))
    return views


def sum_training_run_threshold_view(view: TrainingRunThresholdView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


@dataclass
class TrainingRunThresholdReport:
    """Totals of training run thresholds by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_training_run_threshold_report(
    title: str,
    items: list[TrainingRunThreshold],
    clock: Clock,
) -> TrainingRunThresholdReport:
    groups: dict[str, list[TrainingRunThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TrainingRunThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunThresholdCoordinator:
    """Moves training run thresholds through their life cycle and keeps a journal of what it did."""

    store: TrainingRunThresholdStore
    validator: TrainingRunThresholdValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run threshold {code} not found")
        result = self.engine.compute(item)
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


def new_training_run_threshold_coordinator(
    store: TrainingRunThresholdStore,
    clock: Clock,
) -> TrainingRunThresholdCoordinator:
    return TrainingRunThresholdCoordinator(
        store=store,
        validator=default_training_run_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_threshold_engine(),
    )


def training_run_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39621.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39621.0:
            break
        spent += amount
        accepted += 1
    return accepted


def training_run_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def training_run_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
