"""Cell run assignments: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.baseline.manual_notebook_plan import manual_notebook_plan_weight
from acme_data.domains.notebooks.notebook.baseline.notebook_window import NotebookWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunAssignmentStatus(StrEnum):
    """Where a cell run assignment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CellRunAssignment:
    """The record of a cell run assignment and its current status."""

    code: str
    name: str
    feature_name: str
    timezone: str
    title: str
    phone: str
    starts_at: int
    status: CellRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunAssignmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunAssignmentStatus) -> bool:
        match self.status:
            case CellRunAssignmentStatus.CREATED:
                return next_ == CellRunAssignmentStatus.PUBLISHED or next_ == CellRunAssignmentStatus.RETIRED
            case CellRunAssignmentStatus.VALIDATED:
                match next_:
                    case CellRunAssignmentStatus.PUBLISHED | CellRunAssignmentStatus.RETIRED:
                        return True
                return False
            case CellRunAssignmentStatus.PUBLISHED:
                return next_ == CellRunAssignmentStatus.RETIRED
        return False

    def move_to(self, next_: CellRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> CellRunAssignment:
        return CellRunAssignment(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            timezone=self.timezone,
            title=self.title,
            phone=self.phone,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_assignment(code: str, name: str) -> CellRunAssignment:
    """Starts a cell run assignment in status created."""
    return CellRunAssignment(
        code=code,
        name=name,
        feature_name="",
        timezone="",
        title="",
        phone="",
        starts_at=0,
        status=CellRunAssignmentStatus.CREATED,
    )


class CellRunAssignmentRule(Protocol):
    """A rule a cell run assignment must pass. Check returns its problems, or none."""

    def check(self, item: CellRunAssignment) -> list[str]: ...


@dataclass
class CellRunAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: CellRunAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunAssignmentRequiredFeatureNameRule:
    message: str

    def check(self, item: CellRunAssignment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: CellRunAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunAssignmentStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CellRunAssignment) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunAssignmentRequiredTimezoneRule:
    message: str

    def check(self, item: CellRunAssignment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunAssignmentValidator:
    """Runs every rule of a cell run assignment."""

    rules: list[CellRunAssignmentRule]

    def validate(self, item: CellRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_assignment_validator() -> CellRunAssignmentValidator:
    return CellRunAssignmentValidator(
        rules=[CellRunAssignmentCodeLengthRule(max_length=255), CellRunAssignmentRequiredFeatureNameRule(message="cell run assignment needs an entry"), CellRunAssignmentCodePrefixRule(prefix="REF"), CellRunAssignmentStartsAtRangeRule(min=32, max=86400), CellRunAssignmentRequiredTimezoneRule(message="cell run assignment needs a value")],
    )


class CellRunAssignmentStore(Protocol):
    """Keeps cell run assignments by code."""

    def find(self, code: str) -> CellRunAssignment | None: ...

    def save(self, item: CellRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunAssignment]: ...


@dataclass
class MemoryCellRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunAssignment]
    order: list[str]

    def find(self, code: str) -> CellRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunAssignment) -> None:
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

    def list(self) -> list[CellRunAssignment]:
        out: list[CellRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_assignment_store() -> CellRunAssignmentStore:
    return MemoryCellRunAssignmentStore(items={}, order=[])


@dataclass
class CachedCellRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunAssignmentStore
    entries: dict[str, CellRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunAssignment]:
        return self.inner.list()


def new_cached_cell_run_assignment_store(
    inner: MemoryCellRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> CellRunAssignmentStore:
    return CachedCellRunAssignmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunAssignmentQuery:
    """Selects cell run assignments. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunAssignment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunAssignment]) -> list[CellRunAssignment]:
        matched: list[CellRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_assignments(
    store: CellRunAssignmentStore,
    query: CellRunAssignmentQuery,
) -> list[CellRunAssignment]:
    return query.apply(store.list())


@dataclass
class CellRunAssignmentReport:
    """Totals of cell run assignments by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_cell_run_assignment_report(
    title: str,
    items: list[CellRunAssignment],
    clock: Clock,
) -> CellRunAssignmentReport:
    groups: dict[str, list[CellRunAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CellRunAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CellRunAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunAssignmentWorkflow:
    """Moves cell run assignments through their life cycle and keeps a journal of what it did."""

    store: CellRunAssignmentStore
    validator: CellRunAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunAssignmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunAssignmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cell_run_assignment_workflow(store: CellRunAssignmentStore, clock: Clock) -> CellRunAssignmentWorkflow:
    return CellRunAssignmentWorkflow(
        store=store,
        validator=default_cell_run_assignment_validator(),
        clock=clock,
        journal=[],
    )


def classify_cell_run_assignment(score: float) -> str:
    """Names the band a cell run assignment score falls in."""
    if score < 8.5:
        return "high"
    if score < 90.7:
        return "critical"
    return "low"


def cell_run_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_cell_run_assignment_code(code: str) -> str:
    """Puts a cell run assignment code in its canonical CRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRA-"):
        return clean
    return f"CRA-{clean.replace(' ', '-')}"


def probe_cell_run_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_notebook_windows_for_assignment(items: list[NotebookWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_cell_run_assignments_from_window(items: list[NotebookWindow]) -> list[CellRunAssignment]:
    out: list[CellRunAssignment] = []
    for item in items:
        derived = new_cell_run_assignment(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_cell_run_assignment(item: CellRunAssignment) -> float:
    return manual_notebook_plan_weight(7, True)
