"""Notebook assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookAssignmentStatus(StrEnum):
    """Where a notebook assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class NotebookAssignment:
    """A notebook assignment as the notebook team keeps it."""

    code: str
    label: str
    ratio: float
    weight: float
    revision: int
    reviewer: str
    ends_at: int
    status: NotebookAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: NotebookAssignmentStatus) -> bool:
        match self.status:
            case NotebookAssignmentStatus.NEW:
                return next_ == NotebookAssignmentStatus.DONE
            case NotebookAssignmentStatus.QUEUED:
                match next_:
                    case NotebookAssignmentStatus.FAILED:
                        return True
                return False
            case NotebookAssignmentStatus.RUNNING:
                match next_:
                    case NotebookAssignmentStatus.FAILED:
                        return True
                return False
            case NotebookAssignmentStatus.DONE:
                match next_:
                    case NotebookAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.ends_at) * self.ratio, 2)

    def copy(self) -> NotebookAssignment:
        return NotebookAssignment(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            weight=self.weight,
            revision=self.revision,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_notebook_assignment(code: str, label: str) -> NotebookAssignment:
    """Starts a notebook assignment in status new."""
    return NotebookAssignment(
        code=code,
        label=label,
        ratio=0.0,
        weight=0.0,
        revision=0,
        reviewer="",
        ends_at=0,
        status=NotebookAssignmentStatus.NEW,
    )


class NotebookAssignmentRule(Protocol):
    """A rule a notebook assignment must pass. Check returns its problems, or none."""

    def check(self, item: NotebookAssignment) -> list[str]: ...


@dataclass
class NotebookAssignmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: NotebookAssignment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class NotebookAssignmentRequiredLabelRule:
    message: str

    def check(self, item: NotebookAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: NotebookAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class NotebookAssignmentValidator:
    """Runs every rule of a notebook assignment."""

    rules: list[NotebookAssignmentRule]

    def validate(self, item: NotebookAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_assignment_validator() -> NotebookAssignmentValidator:
    return NotebookAssignmentValidator(
        rules=[NotebookAssignmentRevisionRangeRule(min=64, max=255), NotebookAssignmentRequiredLabelRule(message="notebook assignment needs this field"), NotebookAssignmentLabelLengthRule(max_length=64), NotebookAssignmentAllowedCodeRule(allowed=["fallback"])],
    )


class NotebookAssignmentStore(Protocol):
    """Keeps notebook assignments by code."""

    def find(self, code: str) -> NotebookAssignment | None: ...

    def save(self, item: NotebookAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookAssignment]: ...


@dataclass
class MemoryNotebookAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookAssignment]
    order: list[str]

    def find(self, code: str) -> NotebookAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookAssignment) -> None:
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

    def list(self) -> list[NotebookAssignment]:
        out: list[NotebookAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_assignment_store() -> NotebookAssignmentStore:
    return MemoryNotebookAssignmentStore(items={}, order=[])


@dataclass
class CachedNotebookAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookAssignmentStore
    entries: dict[str, NotebookAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookAssignment]:
        return self.inner.list()


def new_cached_notebook_assignment_store(
    inner: MemoryNotebookAssignmentStore,
    ttl: int,
    clock: Clock,
) -> NotebookAssignmentStore:
    return CachedNotebookAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class NotebookAssignmentQuery:
    """Selects notebook assignments. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookAssignment]) -> list[NotebookAssignment]:
        matched: list[NotebookAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_assignments(
    store: NotebookAssignmentStore,
    query: NotebookAssignmentQuery,
) -> list[NotebookAssignment]:
    return query.apply(store.list())


class NotebookAssignmentFactor(Protocol):
    """One step of the notebook assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookAssignment, value: float) -> float: ...


@dataclass
class CapNotebookAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NotebookAssignmentWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: NotebookAssignment, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class LabelNotebookAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: NotebookAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredNotebookAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NotebookAssignmentEngine:
    """Runs the notebook assignment steps in order and keeps a trace of each."""

    steps: list[NotebookAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: NotebookAssignment) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_notebook_assignment_engine() -> NotebookAssignmentEngine:
    return NotebookAssignmentEngine(
        steps=[CapNotebookAssignmentAdjuster(cap=5813.0), NotebookAssignmentWeightOffsetAdjuster(weight=0.4), LabelNotebookAssignmentAdjuster(factors={"central": 0.96, "north": 0.99}), TieredNotebookAssignmentAdjuster(bounds=[162.0, 2623.0, 2771.0], rates=[0.94, 1.16, 1.02])],
        trace=[],
        floor=0.2,
        ceiling=1758.8,
    )


@dataclass
class NotebookAssignmentView:
    """How screens and exports show a notebook assignment."""

    code_text: str
    label: str
    ratio: str
    weight_text: str
    revision_text: str
    reviewer: str
    ends_at: str
    status_label: str


def to_notebook_assignment_view(item: NotebookAssignment) -> NotebookAssignmentView:
    return NotebookAssignmentView(
        code_text=item.code,
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        weight_text=format(item.weight, ".2f"),
        revision_text=str(item.revision),
        reviewer=item.reviewer,
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_assignment_views(items: list[NotebookAssignment]) -> list[NotebookAssignmentView]:
    views: list[NotebookAssignmentView] = []
    for item in items:
        views.append(to_notebook_assignment_view(item))
    return views


def sum_notebook_assignment_view(view: NotebookAssignmentView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_weight = float(view.weight_text)
    parsed_revision = int(view.revision_text)
    return parsed_ratio + parsed_weight + float(parsed_revision)


@dataclass
class NotebookAssignmentReport:
    """Totals of notebook assignments by label."""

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


def build_notebook_assignment_report(
    title: str,
    items: list[NotebookAssignment],
    clock: Clock,
) -> NotebookAssignmentReport:
    groups: dict[str, list[NotebookAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return NotebookAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookAssignmentService:
    """Moves notebook assignments through their life cycle and keeps a journal of what it did."""

    store: NotebookAssignmentStore
    validator: NotebookAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: NotebookAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookAssignmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookAssignmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook assignment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_notebook_assignment_service(store: NotebookAssignmentStore, clock: Clock) -> NotebookAssignmentService:
    return NotebookAssignmentService(
        store=store,
        validator=default_notebook_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_assignment_engine(),
    )


def merge_notebook_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def notebook_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_notebook_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
