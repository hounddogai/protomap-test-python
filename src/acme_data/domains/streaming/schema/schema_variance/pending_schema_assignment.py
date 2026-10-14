"""Pending schema assignments: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.profile.replay_profile import ReplayProfile
from acme_data.domains.streaming.replay.profile.seasonal_replay_slot import classify_seasonal_replay_slot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingSchemaAssignmentStatus(StrEnum):
    """Where a pending schema assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingSchemaAssignment:
    """The record of a pending schema assignment and its current status."""

    code: str
    label: str
    ceiling: float
    phone: str
    reviewer: str
    status: PendingSchemaAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSchemaAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingSchemaAssignmentStatus) -> bool:
        match self.status:
            case PendingSchemaAssignmentStatus.OPEN:
                match next_:
                    case PendingSchemaAssignmentStatus.RESOLVED:
                        return True
                return False
            case PendingSchemaAssignmentStatus.IN_REVIEW:
                match next_:
                    case PendingSchemaAssignmentStatus.RESOLVED | PendingSchemaAssignmentStatus.ARCHIVED:
                        return True
                return False
            case PendingSchemaAssignmentStatus.RESOLVED:
                return next_ == PendingSchemaAssignmentStatus.ARCHIVED
            case PendingSchemaAssignmentStatus.REOPENED:
                match next_:
                    case PendingSchemaAssignmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingSchemaAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending schema assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.ceiling

    def copy(self) -> PendingSchemaAssignment:
        return PendingSchemaAssignment(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            phone=self.phone,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_schema_assignment(code: str, label: str) -> PendingSchemaAssignment:
    """Starts a pending schema assignment in status open."""
    return PendingSchemaAssignment(
        code=code,
        label=label,
        ceiling=0.0,
        phone="",
        reviewer="",
        status=PendingSchemaAssignmentStatus.OPEN,
    )


class PendingSchemaAssignmentRule(Protocol):
    """A rule a pending schema assignment must pass. Check returns its problems, or none."""

    def check(self, item: PendingSchemaAssignment) -> list[str]: ...


@dataclass
class PendingSchemaAssignmentRequiredReviewerRule:
    message: str

    def check(self, item: PendingSchemaAssignment) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSchemaAssignmentLabelLengthRule:
    max_length: int

    def check(self, item: PendingSchemaAssignment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSchemaAssignmentReviewerLengthRule:
    max_length: int

    def check(self, item: PendingSchemaAssignment) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSchemaAssignmentCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PendingSchemaAssignment) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class PendingSchemaAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PendingSchemaAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSchemaAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: PendingSchemaAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSchemaAssignmentValidator:
    """Runs every rule of a pending schema assignment."""

    rules: list[PendingSchemaAssignmentRule]

    def validate(self, item: PendingSchemaAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingSchemaAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingSchemaAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_schema_assignment_validator() -> PendingSchemaAssignmentValidator:
    return PendingSchemaAssignmentValidator(
        rules=[PendingSchemaAssignmentRequiredReviewerRule(message="pending schema assignment needs a value"), PendingSchemaAssignmentLabelLengthRule(max_length=120), PendingSchemaAssignmentReviewerLengthRule(max_length=32), PendingSchemaAssignmentCeilingRangeRule(min=6.6, max=186.3), PendingSchemaAssignmentRequiredCodeRule(message="pending schema assignment needs an entry"), PendingSchemaAssignmentCodeLengthRule(max_length=120)],
    )


class PendingSchemaAssignmentStore(Protocol):
    """Keeps pending schema assignments by code."""

    def find(self, code: str) -> PendingSchemaAssignment | None: ...

    def save(self, item: PendingSchemaAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingSchemaAssignment]: ...


@dataclass
class MemoryPendingSchemaAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingSchemaAssignment]
    order: list[str]

    def find(self, code: str) -> PendingSchemaAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingSchemaAssignment) -> None:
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

    def list(self) -> list[PendingSchemaAssignment]:
        out: list[PendingSchemaAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_schema_assignment_store() -> PendingSchemaAssignmentStore:
    return MemoryPendingSchemaAssignmentStore(items={}, order=[])


@dataclass
class CachedPendingSchemaAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingSchemaAssignmentStore
    entries: dict[str, PendingSchemaAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingSchemaAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingSchemaAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingSchemaAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingSchemaAssignment]:
        return self.inner.list()


def new_cached_pending_schema_assignment_store(
    inner: MemoryPendingSchemaAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PendingSchemaAssignmentStore:
    return CachedPendingSchemaAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingSchemaAssignmentQuery:
    """Selects pending schema assignments. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingSchemaAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingSchemaAssignment]) -> list[PendingSchemaAssignment]:
        matched: list[PendingSchemaAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_schema_assignments(
    store: PendingSchemaAssignmentStore,
    query: PendingSchemaAssignmentQuery,
) -> list[PendingSchemaAssignment]:
    return query.apply(store.list())


@dataclass
class PendingSchemaAssignmentView:
    """How screens and exports show a pending schema assignment."""

    code: str
    label_text: str
    ceiling: str
    phone: str
    reviewer: str
    status_label: str


def to_pending_schema_assignment_view(item: PendingSchemaAssignment) -> PendingSchemaAssignmentView:
    return PendingSchemaAssignmentView(
        code=item.code,
        label_text=truncate(item.label, 40),
        ceiling=format(item.ceiling, ".2f"),
        phone=item.phone,
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_pending_schema_assignment_views(items: list[PendingSchemaAssignment]) -> list[PendingSchemaAssignmentView]:
    views: list[PendingSchemaAssignmentView] = []
    for item in items:
        views.append(to_pending_schema_assignment_view(item))
    return views


def sum_pending_schema_assignment_view(view: PendingSchemaAssignmentView) -> float:
    parsed_ceiling = float(view.ceiling)
    return parsed_ceiling


@dataclass
class PendingSchemaAssignmentReport:
    """Totals of pending schema assignments by label."""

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


def build_pending_schema_assignment_report(
    title: str,
    items: list[PendingSchemaAssignment],
    clock: Clock,
) -> PendingSchemaAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingSchemaAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_schema_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-schema-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_schema_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def pending_schema_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2738.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2738.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_pending_schema_assignment_code(code: str) -> str:
    """Puts a pending schema assignment code in its canonical PSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSA-"):
        return clean
    return f"PSA-{clean.replace(' ', '-')}"


def summarize_replay_profiles_for_assignment(items: list[ReplayProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_schema_assignments_from_profile(items: list[ReplayProfile]) -> list[PendingSchemaAssignment]:
    out: list[PendingSchemaAssignment] = []
    for item in items:
        derived = new_pending_schema_assignment(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_pending_schema_assignment(item: PendingSchemaAssignment) -> str:
    return classify_seasonal_replay_slot(item.measured_value())
