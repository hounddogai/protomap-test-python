"""Default cell run assignments: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultCellRunAssignmentStatus(StrEnum):
    """Where a default cell run assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultCellRunAssignment:
    """A default cell run assignment. Its code is unique within a tenant."""

    code: str
    title: str
    amount: float
    name: str
    threshold: float
    job_id: str
    status: DefaultCellRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCellRunAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultCellRunAssignmentStatus) -> bool:
        match self.status:
            case DefaultCellRunAssignmentStatus.PLANNED:
                match next_:
                    case DefaultCellRunAssignmentStatus.IN_PROGRESS | DefaultCellRunAssignmentStatus.COMPLETED:
                        return True
                return False
            case DefaultCellRunAssignmentStatus.SCHEDULED:
                return next_ == DefaultCellRunAssignmentStatus.COMPLETED or next_ == DefaultCellRunAssignmentStatus.CANCELLED
            case DefaultCellRunAssignmentStatus.IN_PROGRESS:
                match next_:
                    case DefaultCellRunAssignmentStatus.CANCELLED:
                        return True
                return False
            case DefaultCellRunAssignmentStatus.COMPLETED:
                return next_ == DefaultCellRunAssignmentStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultCellRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cell run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default cell run assignment'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.threshold * self.amount, 2)

    def copy(self) -> DefaultCellRunAssignment:
        return DefaultCellRunAssignment(
            code=self.code,
            title=self.title,
            amount=self.amount,
            name=self.name,
            threshold=self.threshold,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_cell_run_assignment(code: str, title: str) -> DefaultCellRunAssignment:
    """Starts a default cell run assignment in status planned."""
    return DefaultCellRunAssignment(
        code=code,
        title=title,
        amount=0.0,
        name="",
        threshold=0.0,
        job_id="",
        status=DefaultCellRunAssignmentStatus.PLANNED,
    )


class DefaultCellRunAssignmentRule(Protocol):
    """A rule a default cell run assignment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCellRunAssignment) -> list[str]: ...


@dataclass
class DefaultCellRunAssignmentRequiredCodeRule:
    message: str

    def check(self, item: DefaultCellRunAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunAssignmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: DefaultCellRunAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class DefaultCellRunAssignmentRequiredTitleRule:
    message: str

    def check(self, item: DefaultCellRunAssignment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunAssignmentRequiredJobIdRule:
    message: str

    def check(self, item: DefaultCellRunAssignment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunAssignmentValidator:
    """Runs every rule of a default cell run assignment."""

    rules: list[DefaultCellRunAssignmentRule]

    def validate(self, item: DefaultCellRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCellRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCellRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cell_run_assignment_validator() -> DefaultCellRunAssignmentValidator:
    return DefaultCellRunAssignmentValidator(
        rules=[DefaultCellRunAssignmentRequiredCodeRule(message="default cell run assignment needs this field"), DefaultCellRunAssignmentAllowedTitleRule(allowed=[]), DefaultCellRunAssignmentRequiredTitleRule(message="default cell run assignment needs a value"), DefaultCellRunAssignmentRequiredJobIdRule(message="default cell run assignment needs an entry")],
    )


class DefaultCellRunAssignmentStore(Protocol):
    """Keeps default cell run assignments by code."""

    def find(self, code: str) -> DefaultCellRunAssignment | None: ...

    def save(self, item: DefaultCellRunAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCellRunAssignment]: ...


@dataclass
class MemoryDefaultCellRunAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCellRunAssignment]
    order: list[str]

    def find(self, code: str) -> DefaultCellRunAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCellRunAssignment) -> None:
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

    def list(self) -> list[DefaultCellRunAssignment]:
        out: list[DefaultCellRunAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cell_run_assignment_store() -> DefaultCellRunAssignmentStore:
    return MemoryDefaultCellRunAssignmentStore(items={}, order=[])


@dataclass
class CachedDefaultCellRunAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCellRunAssignmentStore
    entries: dict[str, DefaultCellRunAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCellRunAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCellRunAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCellRunAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCellRunAssignment]:
        return self.inner.list()


def new_cached_default_cell_run_assignment_store(
    inner: MemoryDefaultCellRunAssignmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultCellRunAssignmentStore:
    return CachedDefaultCellRunAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCellRunAssignmentQuery:
    """Selects default cell run assignments. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCellRunAssignment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCellRunAssignment]) -> list[DefaultCellRunAssignment]:
        matched: list[DefaultCellRunAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cell_run_assignments(
    store: DefaultCellRunAssignmentStore,
    query: DefaultCellRunAssignmentQuery,
) -> list[DefaultCellRunAssignment]:
    return query.apply(store.list())


@dataclass
class DefaultCellRunAssignmentView:
    """How screens and exports show a default cell run assignment."""

    code: str
    title_text: str
    amount: str
    name: str
    threshold: str
    job_id: str
    status_label: str


def to_default_cell_run_assignment_view(item: DefaultCellRunAssignment) -> DefaultCellRunAssignmentView:
    return DefaultCellRunAssignmentView(
        code=item.code,
        title_text=item.title,
        amount=format(item.amount, ".2f"),
        name=truncate(item.name, 40),
        threshold=format(item.threshold, ".2f"),
        job_id=truncate(item.job_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_cell_run_assignment_views(
    items: list[DefaultCellRunAssignment],
) -> list[DefaultCellRunAssignmentView]:
    views: list[DefaultCellRunAssignmentView] = []
    for item in items:
        views.append(to_default_cell_run_assignment_view(item))
    return views


def sum_default_cell_run_assignment_view(view: DefaultCellRunAssignmentView) -> float:
    parsed_amount = float(view.amount)
    parsed_threshold = float(view.threshold)
    return parsed_amount + parsed_threshold


@dataclass
class DefaultCellRunAssignmentReport:
    """Totals of default cell run assignments by title."""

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


def build_default_cell_run_assignment_report(
    title: str,
    items: list[DefaultCellRunAssignment],
    clock: Clock,
) -> DefaultCellRunAssignmentReport:
    groups: dict[str, list[DefaultCellRunAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultCellRunAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return DefaultCellRunAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_cell_run_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_cell_run_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47907.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47907.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_cell_run_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def probe_default_cell_run_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-cell-run-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
