"""Training run summaries: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class TrainingRunSummaryStatus(StrEnum):
    """Where a training run summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TrainingRunSummary:
    """One training run summary, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    margin: float
    summary: str
    revision: int
    budget: float
    attributes: dict[str, str]
    status: TrainingRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunSummaryStatus) -> bool:
        match self.status:
            case TrainingRunSummaryStatus.PLANNED:
                return next_ == TrainingRunSummaryStatus.SCHEDULED or next_ == TrainingRunSummaryStatus.COMPLETED
            case TrainingRunSummaryStatus.SCHEDULED:
                return next_ == TrainingRunSummaryStatus.CANCELLED
            case TrainingRunSummaryStatus.IN_PROGRESS:
                match next_:
                    case TrainingRunSummaryStatus.COMPLETED:
                        return True
                return False
            case TrainingRunSummaryStatus.COMPLETED:
                match next_:
                    case TrainingRunSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.budget + float(self.revision), 2)

    def copy(self) -> TrainingRunSummary:
        return TrainingRunSummary(
            code=self.code,
            title=self.title,
            currency=self.currency,
            margin=self.margin,
            summary=self.summary,
            revision=self.revision,
            budget=self.budget,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_training_run_summary(code: str, title: str) -> TrainingRunSummary:
    """Starts a training run summary in status planned."""
    return TrainingRunSummary(
        code=code,
        title=title,
        currency="",
        margin=0.0,
        summary="",
        revision=0,
        budget=0.0,
        attributes={},
        status=TrainingRunSummaryStatus.PLANNED,
    )


class TrainingRunSummaryRule(Protocol):
    """A rule a training run summary must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunSummary) -> list[str]: ...


@dataclass
class TrainingRunSummaryAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: TrainingRunSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is below minimum"]
        return []


@dataclass
class TrainingRunSummaryTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunSummaryRequiredSummaryRule:
    message: str

    def check(self, item: TrainingRunSummary) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunSummaryValidator:
    """Runs every rule of a training run summary."""

    rules: list[TrainingRunSummaryRule]

    def validate(self, item: TrainingRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_summary_validator() -> TrainingRunSummaryValidator:
    return TrainingRunSummaryValidator(
        rules=[TrainingRunSummaryAllowedSummaryRule(allowed=["scheduled", "default", "tiered"]), TrainingRunSummaryTitleLengthRule(max_length=32), TrainingRunSummaryRequiredSummaryRule(message="training run summary needs this field")],
    )


class TrainingRunSummaryStore(Protocol):
    """Keeps training run summaries by code."""

    def find(self, code: str) -> TrainingRunSummary | None: ...

    def save(self, item: TrainingRunSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunSummary]: ...


@dataclass
class MemoryTrainingRunSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunSummary]
    order: list[str]

    def find(self, code: str) -> TrainingRunSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunSummary) -> None:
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

    def list(self) -> list[TrainingRunSummary]:
        out: list[TrainingRunSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_summary_store() -> TrainingRunSummaryStore:
    return MemoryTrainingRunSummaryStore(items={}, order=[])


@dataclass
class CachedTrainingRunSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunSummaryStore
    entries: dict[str, TrainingRunSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunSummary]:
        return self.inner.list()


def new_cached_training_run_summary_store(
    inner: MemoryTrainingRunSummaryStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunSummaryStore:
    return CachedTrainingRunSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunSummaryQuery:
    """Selects training run summaries. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunSummary]) -> list[TrainingRunSummary]:
        matched: list[TrainingRunSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_summaries(
    store: TrainingRunSummaryStore,
    query: TrainingRunSummaryQuery,
) -> list[TrainingRunSummary]:
    return query.apply(store.list())


class TrainingRunSummaryAdjuster(Protocol):
    """One step of the training run summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunSummary, value: float) -> float: ...


@dataclass
class TitleTrainingRunSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TrainingRunSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TrainingRunSummaryBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: TrainingRunSummary, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class PercentTrainingRunSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTrainingRunSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TrainingRunSummaryEngine:
    """Runs the training run summary steps in order and keeps a trace of each."""

    steps: list[TrainingRunSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunSummary) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_summary_engine() -> TrainingRunSummaryEngine:
    return TrainingRunSummaryEngine(
        steps=[TitleTrainingRunSummaryAdjuster(factors={"retail": 0.88}), TrainingRunSummaryBudgetOffsetAdjuster(weight=1.08), PercentTrainingRunSummaryAdjuster(percent=3.3), MinimumTrainingRunSummaryAdjuster(minimum=49.7)],
        trace=[],
        floor=0.1,
        ceiling=18990.7,
    )


@dataclass
class TrainingRunSummaryView:
    """How screens and exports show a training run summary."""

    code: str
    title: str
    currency: str
    margin: str
    summary: str
    revision_text: str
    budget: str
    status_label: str


def to_training_run_summary_view(item: TrainingRunSummary) -> TrainingRunSummaryView:
    return TrainingRunSummaryView(
        code=item.code,
        title=item.title,
        currency=item.currency,
        margin=format(item.margin, ".2f"),
        summary=item.summary,
        revision_text=str(item.revision),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_summary_views(items: list[TrainingRunSummary]) -> list[TrainingRunSummaryView]:
    views: list[TrainingRunSummaryView] = []
    for item in items:
        views.append(to_training_run_summary_view(item))
    return views


def sum_training_run_summary_view(view: TrainingRunSummaryView) -> float:
    parsed_margin = float(view.margin)
    parsed_revision = int(view.revision_text)
    parsed_budget = float(view.budget)
    return parsed_margin + float(parsed_revision) + parsed_budget


@dataclass
class TrainingRunSummaryDesk:
    """Moves training run summaries through their life cycle and keeps a journal of what it did."""

    store: TrainingRunSummaryStore
    validator: TrainingRunSummaryValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run summary {code} not found")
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


def new_training_run_summary_desk(store: TrainingRunSummaryStore, clock: Clock) -> TrainingRunSummaryDesk:
    return TrainingRunSummaryDesk(
        store=store,
        validator=default_training_run_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_summary_engine(),
    )


def training_run_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74134.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74134.0:
            break
        spent += amount
        accepted += 1
    return accepted


def training_run_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_training_run_summary_code(code: str) -> str:
    """Puts a training run summary code in its canonical TRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRS-"):
        return clean
    return f"TRS-{clean.replace(' ', '-')}"


def training_run_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
