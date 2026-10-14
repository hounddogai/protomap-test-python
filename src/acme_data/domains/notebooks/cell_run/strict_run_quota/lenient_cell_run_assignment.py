"""Lenient cell run assignments: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_ledger.fallback_notebook_adjustment import (
    normalize_fallback_notebook_adjustment_code,
)
from acme_data.domains.notebooks.notebook.notebook_ledger.legacy_notebook_ledger import LegacyNotebookLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientCellRunAssignmentStatus(StrEnum):
    """Where a lenient cell run assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientCellRunAssignment:
    """A lenient cell run assignment. Its code is unique within a tenant."""

    code: str
    label: str
    revision: int
    category: str
    attributes: dict[str, str]
    status: LenientCellRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCellRunAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientCellRunAssignmentStatus) -> bool:
        match self.status:
            case LenientCellRunAssignmentStatus.NEW:
                match next_:
                    case LenientCellRunAssignmentStatus.RUNNING | LenientCellRunAssignmentStatus.DONE:
                        return True
                return False
            case LenientCellRunAssignmentStatus.QUEUED:
                return next_ == LenientCellRunAssignmentStatus.FAILED
            case LenientCellRunAssignmentStatus.RUNNING:
                return next_ == LenientCellRunAssignmentStatus.FAILED
            case LenientCellRunAssignmentStatus.DONE:
                return next_ == LenientCellRunAssignmentStatus.FAILED
        return False

    def move_to(self, next_: LenientCellRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cell run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'lenient cell run assignment'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> LenientCellRunAssignment:
        return LenientCellRunAssignment(
            code=self.code,
            label=self.label,
            revision=self.revision,
            category=self.category,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_cell_run_assignment(code: str, label: str) -> LenientCellRunAssignment:
    """Starts a lenient cell run assignment in status new."""
    return LenientCellRunAssignment(
        code=code,
        label=label,
        revision=0,
        category="",
        attributes={},
        status=LenientCellRunAssignmentStatus.NEW,
    )


class LenientCellRunAssignmentRule(Protocol):
    """A rule a lenient cell run assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientCellRunAssignment) -> list[str]: ...


@dataclass
class LenientCellRunAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: LenientCellRunAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientCellRunAssignmentCategoryLengthRule:
    max_length: int

    def check(self, item: LenientCellRunAssignment) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCellRunAssignmentAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: LenientCellRunAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is blocked"]
        return []


@dataclass
class LenientCellRunAssignmentValidator:
    """Runs every rule of a lenient cell run assignment."""

    rules: list[LenientCellRunAssignmentRule]

    def validate(self, item: LenientCellRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCellRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCellRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cell_run_assignment_validator() -> LenientCellRunAssignmentValidator:
    return LenientCellRunAssignmentValidator(
        rules=[LenientCellRunAssignmentCodePrefixRule(prefix="X"), LenientCellRunAssignmentCategoryLengthRule(max_length=16), LenientCellRunAssignmentAllowedCategoryRule(allowed=["pending", "manual"])],
    )


class LenientCellRunAssignmentStore(Protocol):
    """Keeps lenient cell run assignments by code."""

    def find(self, code: str) -> LenientCellRunAssignment | None: ...

    def save(self, item: LenientCellRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCellRunAssignment]: ...


@dataclass
class MemoryLenientCellRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCellRunAssignment]
    order: list[str]

    def find(self, code: str) -> LenientCellRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCellRunAssignment) -> None:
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

    def list(self) -> list[LenientCellRunAssignment]:
        out: list[LenientCellRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cell_run_assignment_store() -> LenientCellRunAssignmentStore:
    return MemoryLenientCellRunAssignmentStore(items={}, order=[])


@dataclass
class CachedLenientCellRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCellRunAssignmentStore
    entries: dict[str, LenientCellRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCellRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCellRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCellRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCellRunAssignment]:
        return self.inner.list()


def new_cached_lenient_cell_run_assignment_store(
    inner: MemoryLenientCellRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> LenientCellRunAssignmentStore:
    return CachedLenientCellRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCellRunAssignmentQuery:
    """Selects lenient cell run assignments. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCellRunAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCellRunAssignment]) -> list[LenientCellRunAssignment]:
        matched: list[LenientCellRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cell_run_assignments(
    store: LenientCellRunAssignmentStore,
    query: LenientCellRunAssignmentQuery,
) -> list[LenientCellRunAssignment]:
    return query.apply(store.list())


class LenientCellRunAssignmentModifier(Protocol):
    """One step of the lenient cell run assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCellRunAssignment, value: float) -> float: ...


@dataclass
class CategoryLenientCellRunAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LenientCellRunAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapLenientCellRunAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientCellRunAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientCellRunAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientCellRunAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientCellRunAssignmentEngine:
    """Runs the lenient cell run assignment steps in order and keeps a trace of each."""

    steps: list[LenientCellRunAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientCellRunAssignment) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LenientCellRunAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_cell_run_assignment_engine() -> LenientCellRunAssignmentEngine:
    return LenientCellRunAssignmentEngine(
        steps=[CategoryLenientCellRunAssignmentAdjuster(factors={"north": 1.35, "central": 1.12}), CapLenientCellRunAssignmentAdjuster(cap=42378.0), RoundingLenientCellRunAssignmentAdjuster(step=5.0)],
        trace=[],
        floor=4.1,
        ceiling=35276.9,
    )


@dataclass
class LenientCellRunAssignmentView:
    """How screens and exports show a lenient cell run assignment."""

    code: str
    label_text: str
    revision: str
    category: str
    status_label: str


def to_lenient_cell_run_assignment_view(item: LenientCellRunAssignment) -> LenientCellRunAssignmentView:
    return LenientCellRunAssignmentView(
        code=item.code,
        label_text=truncate(item.label, 120),
        revision=str(item.revision),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_cell_run_assignment_views(
    items: list[LenientCellRunAssignment],
) -> list[LenientCellRunAssignmentView]:
    views: list[LenientCellRunAssignmentView] = []
    for item in items:
        views.append(to_lenient_cell_run_assignment_view(item))
    return views


def sum_lenient_cell_run_assignment_view(view: LenientCellRunAssignmentView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class LenientCellRunAssignmentReport:
    """Totals of lenient cell run assignments by category."""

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


def build_lenient_cell_run_assignment_report(
    title: str,
    items: list[LenientCellRunAssignment],
    clock: Clock,
) -> LenientCellRunAssignmentReport:
    groups: dict[str, list[LenientCellRunAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientCellRunAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LenientCellRunAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_cell_run_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_cell_run_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_legacy_notebook_ledgers_for_assignment(items: list[LegacyNotebookLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_lenient_cell_run_assignments_from_ledger(
    items: list[LegacyNotebookLedger],
) -> list[LenientCellRunAssignment]:
    out: list[LenientCellRunAssignment] = []
    for item in items:
        derived = new_lenient_cell_run_assignment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_lenient_cell_run_assignment(item: LenientCellRunAssignment) -> str:
    return normalize_fallback_notebook_adjustment_code(item.code)
