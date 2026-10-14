"""Default snapshot assignments: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultSnapshotAssignmentStatus(StrEnum):
    """Where a default snapshot assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultSnapshotAssignment:
    """A default snapshot assignment. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    created_at: int
    category: str
    score: float
    schema_version: int
    ends_at: int
    tags: list[str]
    null_ratio: float
    status: DefaultSnapshotAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSnapshotAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultSnapshotAssignmentStatus) -> bool:
        match self.status:
            case DefaultSnapshotAssignmentStatus.DRAFT:
                return next_ == DefaultSnapshotAssignmentStatus.SUSPENDED
            case DefaultSnapshotAssignmentStatus.PENDING:
                match next_:
                    case DefaultSnapshotAssignmentStatus.ACTIVE | DefaultSnapshotAssignmentStatus.CLOSED:
                        return True
                return False
            case DefaultSnapshotAssignmentStatus.ACTIVE:
                return next_ == DefaultSnapshotAssignmentStatus.SUSPENDED or next_ == DefaultSnapshotAssignmentStatus.CLOSED
            case DefaultSnapshotAssignmentStatus.SUSPENDED:
                return next_ == DefaultSnapshotAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: DefaultSnapshotAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default snapshot assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'default snapshot assignment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(self.null_ratio + self.score, 2)

    def copy(self) -> DefaultSnapshotAssignment:
        return DefaultSnapshotAssignment(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            created_at=self.created_at,
            category=self.category,
            score=self.score,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            tags=self.tags,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_snapshot_assignment(code: str, label: str) -> DefaultSnapshotAssignment:
    """Starts a default snapshot assignment in status draft."""
    return DefaultSnapshotAssignment(
        code=code,
        label=label,
        row_count=0,
        created_at=0,
        category="",
        score=0.0,
        schema_version=0,
        ends_at=0,
        tags=[],
        null_ratio=0.0,
        status=DefaultSnapshotAssignmentStatus.DRAFT,
    )


class DefaultSnapshotAssignmentRule(Protocol):
    """A rule a default snapshot assignment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSnapshotAssignment) -> list[str]: ...


@dataclass
class DefaultSnapshotAssignmentRowCountRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSnapshotAssignment) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSnapshotAssignmentRequiredLabelRule:
    message: str

    def check(self, item: DefaultSnapshotAssignment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSnapshotAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotAssignmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DefaultSnapshotAssignment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DefaultSnapshotAssignmentValidator:
    """Runs every rule of a default snapshot assignment."""

    rules: list[DefaultSnapshotAssignmentRule]

    def validate(self, item: DefaultSnapshotAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultSnapshotAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSnapshotAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_snapshot_assignment_validator() -> DefaultSnapshotAssignmentValidator:
    return DefaultSnapshotAssignmentValidator(
        rules=[DefaultSnapshotAssignmentRowCountRangeRule(min=64, max=3600), DefaultSnapshotAssignmentRequiredLabelRule(message="default snapshot assignment needs a value"), DefaultSnapshotAssignmentLabelLengthRule(max_length=1000), DefaultSnapshotAssignmentTagsLimitRule(max_count=16, banned=["tiered"])],
    )


class DefaultSnapshotAssignmentStore(Protocol):
    """Keeps default snapshot assignments by code."""

    def find(self, code: str) -> DefaultSnapshotAssignment | None: ...

    def save(self, item: DefaultSnapshotAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSnapshotAssignment]: ...


@dataclass
class MemoryDefaultSnapshotAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSnapshotAssignment]
    order: list[str]

    def find(self, code: str) -> DefaultSnapshotAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSnapshotAssignment) -> None:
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

    def list(self) -> list[DefaultSnapshotAssignment]:
        out: list[DefaultSnapshotAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_snapshot_assignment_store() -> DefaultSnapshotAssignmentStore:
    return MemoryDefaultSnapshotAssignmentStore(items={}, order=[])


@dataclass
class CachedDefaultSnapshotAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSnapshotAssignmentStore
    entries: dict[str, DefaultSnapshotAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSnapshotAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSnapshotAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSnapshotAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSnapshotAssignment]:
        return self.inner.list()


def new_cached_default_snapshot_assignment_store(
    inner: MemoryDefaultSnapshotAssignmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultSnapshotAssignmentStore:
    return CachedDefaultSnapshotAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSnapshotAssignmentQuery:
    """Selects default snapshot assignments. Empty fields match all."""

    category: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSnapshotAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSnapshotAssignment]) -> list[DefaultSnapshotAssignment]:
        matched: list[DefaultSnapshotAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_snapshot_assignments(
    store: DefaultSnapshotAssignmentStore,
    query: DefaultSnapshotAssignmentQuery,
) -> list[DefaultSnapshotAssignment]:
    return query.apply(store.list())


@dataclass
class DefaultSnapshotAssignmentView:
    """How screens and exports show a default snapshot assignment."""

    code: str
    label: str
    row_count: str
    created_at_text: str
    category: str
    score_text: str
    schema_version: str
    ends_at_text: str
    null_ratio_text: str
    status_label: str


def to_default_snapshot_assignment_view(item: DefaultSnapshotAssignment) -> DefaultSnapshotAssignmentView:
    return DefaultSnapshotAssignmentView(
        code=truncate(item.code, 40),
        label=item.label,
        row_count=str(item.row_count),
        created_at_text=str(item.created_at),
        category=truncate(item.category, 120),
        score_text=format(item.score, ".2f"),
        schema_version=str(item.schema_version),
        ends_at_text=str(item.ends_at),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_snapshot_assignment_views(
    items: list[DefaultSnapshotAssignment],
) -> list[DefaultSnapshotAssignmentView]:
    views: list[DefaultSnapshotAssignmentView] = []
    for item in items:
        views.append(to_default_snapshot_assignment_view(item))
    return views


def sum_default_snapshot_assignment_view(view: DefaultSnapshotAssignmentView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_created_at = int(view.created_at_text)
    parsed_score = float(view.score_text)
    return float(parsed_row_count) + float(parsed_created_at) + parsed_score


@dataclass
class DefaultSnapshotAssignmentReport:
    """Totals of default snapshot assignments by category."""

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


def build_default_snapshot_assignment_report(
    title: str,
    items: list[DefaultSnapshotAssignment],
    clock: Clock,
) -> DefaultSnapshotAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultSnapshotAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_snapshot_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69930.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69930.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_snapshot_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_snapshot_assignment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_default_snapshot_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-snapshot-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
