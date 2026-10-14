"""Notebook summaries: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_threshold.parameter_entry import (
    ParameterEntry,
    parameter_entry_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookSummaryStatus(StrEnum):
    """Where a notebook summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class NotebookSummary:
    """One notebook summary, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    schema_version: int
    weight: float
    status: NotebookSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: NotebookSummaryStatus) -> bool:
        match self.status:
            case NotebookSummaryStatus.PLANNED:
                match next_:
                    case NotebookSummaryStatus.IN_PROGRESS | NotebookSummaryStatus.CANCELLED:
                        return True
                return False
            case NotebookSummaryStatus.SCHEDULED:
                return next_ == NotebookSummaryStatus.COMPLETED
            case NotebookSummaryStatus.IN_PROGRESS:
                match next_:
                    case NotebookSummaryStatus.COMPLETED:
                        return True
                return False
            case NotebookSummaryStatus.COMPLETED:
                return next_ == NotebookSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: NotebookSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.revision) * self.weight, 2)

    def copy(self) -> NotebookSummary:
        return NotebookSummary(
            code=self.code,
            title=self.title,
            revision=self.revision,
            schema_version=self.schema_version,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_summary(code: str, title: str) -> NotebookSummary:
    """Starts a notebook summary in status planned."""
    return NotebookSummary(
        code=code,
        title=title,
        revision=0,
        schema_version=0,
        weight=0.0,
        status=NotebookSummaryStatus.PLANNED,
    )


class NotebookSummaryRule(Protocol):
    """A rule a notebook summary must pass. Check returns its problems, or none."""

    def check(self, item: NotebookSummary) -> list[str]: ...


@dataclass
class NotebookSummaryRevisionRangeRule:
    min: int
    max: int

    def check(self, item: NotebookSummary) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookSummaryCodeLengthRule:
    max_length: int

    def check(self, item: NotebookSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookSummaryWeightRangeRule:
    min: float
    max: float

    def check(self, item: NotebookSummary) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class NotebookSummaryAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class NotebookSummaryRequiredCodeRule:
    message: str

    def check(self, item: NotebookSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookSummaryValidator:
    """Runs every rule of a notebook summary."""

    rules: list[NotebookSummaryRule]

    def validate(self, item: NotebookSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_summary_validator() -> NotebookSummaryValidator:
    return NotebookSummaryValidator(
        rules=[NotebookSummaryRevisionRangeRule(min=80, max=255), NotebookSummaryCodeLengthRule(max_length=80), NotebookSummaryWeightRangeRule(min=3.8, max=2394.5), NotebookSummaryAllowedCodeRule(allowed=["scheduled"]), NotebookSummaryRequiredCodeRule(message="notebook summary needs an entry")],
    )


class NotebookSummaryStore(Protocol):
    """Keeps notebook summaries by code."""

    def find(self, code: str) -> NotebookSummary | None: ...

    def save(self, item: NotebookSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookSummary]: ...


@dataclass
class MemoryNotebookSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookSummary]
    order: list[str]

    def find(self, code: str) -> NotebookSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookSummary) -> None:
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

    def list(self) -> list[NotebookSummary]:
        out: list[NotebookSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_summary_store() -> NotebookSummaryStore:
    return MemoryNotebookSummaryStore(items={}, order=[])


@dataclass
class CachedNotebookSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookSummaryStore
    entries: dict[str, NotebookSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookSummary]:
        return self.inner.list()


def new_cached_notebook_summary_store(
    inner: MemoryNotebookSummaryStore,
    ttl: int,
    clock: Clock,
) -> NotebookSummaryStore:
    return CachedNotebookSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookSummaryQuery:
    """Selects notebook summaries. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookSummary]) -> list[NotebookSummary]:
        matched: list[NotebookSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_summaries(store: NotebookSummaryStore, query: NotebookSummaryQuery) -> list[NotebookSummary]:
    return query.apply(store.list())


class NotebookSummaryFactor(Protocol):
    """One step of the notebook summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookSummary, value: float) -> float: ...


@dataclass
class TitleNotebookSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: NotebookSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentNotebookSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NotebookSummaryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: NotebookSummary, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class RoundingNotebookSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NotebookSummaryEngine:
    """Runs the notebook summary steps in order and keeps a trace of each."""

    steps: list[NotebookSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: NotebookSummary) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[NotebookSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_notebook_summary_engine() -> NotebookSummaryEngine:
    return NotebookSummaryEngine(
        steps=[TitleNotebookSummaryAdjuster(factors={"west": 0.88, "south": 1.02}), PercentNotebookSummaryAdjuster(percent=-19.2), NotebookSummaryWeightOffsetAdjuster(weight=1.52), RoundingNotebookSummaryAdjuster(step=5.0)],
        trace=[],
        floor=3.6,
        ceiling=33574.3,
    )


@dataclass
class NotebookSummaryView:
    """How screens and exports show a notebook summary."""

    code: str
    title: str
    revision: str
    schema_version: str
    weight: str
    status_label: str


def to_notebook_summary_view(item: NotebookSummary) -> NotebookSummaryView:
    return NotebookSummaryView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 40),
        revision=str(item.revision),
        schema_version=str(item.schema_version),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_summary_views(items: list[NotebookSummary]) -> list[NotebookSummaryView]:
    views: list[NotebookSummaryView] = []
    for item in items:
        views.append(to_notebook_summary_view(item))
    return views


def sum_notebook_summary_view(view: NotebookSummaryView) -> float:
    parsed_revision = int(view.revision)
    parsed_schema_version = int(view.schema_version)
    parsed_weight = float(view.weight)
    return float(parsed_revision) + float(parsed_schema_version) + parsed_weight


@dataclass
class NotebookSummaryReport:
    """Totals of notebook summaries by title."""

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


def build_notebook_summary_report(title: str, items: list[NotebookSummary], clock: Clock) -> NotebookSummaryReport:
    groups: dict[str, list[NotebookSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return NotebookSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookSummaryWorkflow:
    """Moves notebook summaries through their life cycle and keeps a journal of what it did."""

    store: NotebookSummaryStore
    validator: NotebookSummaryValidator
    clock: Clock
    journal: list[str]
    engine: NotebookSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook summary {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_notebook_summary_workflow(store: NotebookSummaryStore, clock: Clock) -> NotebookSummaryWorkflow:
    return NotebookSummaryWorkflow(
        store=store,
        validator=default_notebook_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_summary_engine(),
    )


def notebook_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4746.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4746.0:
            break
        spent += amount
        accepted += 1
    return accepted


def notebook_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_notebook_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_parameter_entries_for_summary(items: list[ParameterEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_notebook_summaries_from_entry(items: list[ParameterEntry]) -> list[NotebookSummary]:
    out: list[NotebookSummary] = []
    for item in items:
        derived = new_notebook_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_notebook_summary(item: NotebookSummary) -> float:
    return parameter_entry_weight(5, True)
