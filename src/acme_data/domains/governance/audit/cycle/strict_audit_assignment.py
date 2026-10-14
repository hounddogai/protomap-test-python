"""Strict audit assignments: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictAuditAssignmentStatus(StrEnum):
    """Where a strict audit assignment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictAuditAssignment:
    """One strict audit assignment, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    unit: str
    drift: float
    pinned: bool
    score: float
    status: StrictAuditAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAuditAssignmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictAuditAssignmentStatus) -> bool:
        match self.status:
            case StrictAuditAssignmentStatus.OPEN:
                match next_:
                    case StrictAuditAssignmentStatus.RESOLVED:
                        return True
                return False
            case StrictAuditAssignmentStatus.IN_REVIEW:
                match next_:
                    case StrictAuditAssignmentStatus.REOPENED | StrictAuditAssignmentStatus.ARCHIVED:
                        return True
                return False
            case StrictAuditAssignmentStatus.RESOLVED:
                match next_:
                    case StrictAuditAssignmentStatus.REOPENED:
                        return True
                return False
            case StrictAuditAssignmentStatus.REOPENED:
                return next_ == StrictAuditAssignmentStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictAuditAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict audit assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(self.drift * float(self.ends_at), 2)

    def copy(self) -> StrictAuditAssignment:
        return StrictAuditAssignment(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            unit=self.unit,
            drift=self.drift,
            pinned=self.pinned,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_audit_assignment(code: str, title: str) -> StrictAuditAssignment:
    """Starts a strict audit assignment in status open."""
    return StrictAuditAssignment(
        code=code,
        title=title,
        ends_at=0,
        unit="",
        drift=0.0,
        pinned=False,
        score=0.0,
        status=StrictAuditAssignmentStatus.OPEN,
    )


class StrictAuditAssignmentRule(Protocol):
    """A rule a strict audit assignment must pass. Check returns its problems, or none."""

    def check(self, item: StrictAuditAssignment) -> list[str]: ...


@dataclass
class StrictAuditAssignmentPinnedGuardRule:
    limit: int

    def check(self, item: StrictAuditAssignment) -> list[str]:
        if item.pinned and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StrictAuditAssignmentUnitLengthRule:
    max_length: int

    def check(self, item: StrictAuditAssignment) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAuditAssignmentRequiredUnitRule:
    message: str

    def check(self, item: StrictAuditAssignment) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictAuditAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: StrictAuditAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAuditAssignmentValidator:
    """Runs every rule of a strict audit assignment."""

    rules: list[StrictAuditAssignmentRule]

    def validate(self, item: StrictAuditAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictAuditAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictAuditAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_audit_assignment_validator() -> StrictAuditAssignmentValidator:
    return StrictAuditAssignmentValidator(
        rules=[StrictAuditAssignmentPinnedGuardRule(limit=3600), StrictAuditAssignmentUnitLengthRule(max_length=3600), StrictAuditAssignmentRequiredUnitRule(message="strict audit assignment needs this field"), StrictAuditAssignmentTitleLengthRule(max_length=16)],
    )


class StrictAuditAssignmentStore(Protocol):
    """Keeps strict audit assignments by code."""

    def find(self, code: str) -> StrictAuditAssignment | None: ...

    def save(self, item: StrictAuditAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAuditAssignment]: ...


@dataclass
class MemoryStrictAuditAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAuditAssignment]
    order: list[str]

    def find(self, code: str) -> StrictAuditAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAuditAssignment) -> None:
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

    def list(self) -> list[StrictAuditAssignment]:
        out: list[StrictAuditAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_audit_assignment_store() -> StrictAuditAssignmentStore:
    return MemoryStrictAuditAssignmentStore(items={}, order=[])


@dataclass
class CachedStrictAuditAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAuditAssignmentStore
    entries: dict[str, StrictAuditAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAuditAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAuditAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAuditAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAuditAssignment]:
        return self.inner.list()


def new_cached_strict_audit_assignment_store(
    inner: MemoryStrictAuditAssignmentStore,
    ttl: int,
    clock: Clock,
) -> StrictAuditAssignmentStore:
    return CachedStrictAuditAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictAuditAssignmentQuery:
    """Selects strict audit assignments. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAuditAssignment) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAuditAssignment]) -> list[StrictAuditAssignment]:
        matched: list[StrictAuditAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_audit_assignments(
    store: StrictAuditAssignmentStore,
    query: StrictAuditAssignmentQuery,
) -> list[StrictAuditAssignment]:
    return query.apply(store.list())


@dataclass
class StrictAuditAssignmentView:
    """How screens and exports show a strict audit assignment."""

    code_text: str
    title: str
    ends_at: str
    unit: str
    drift: str
    pinned_text: str
    score_text: str
    status_label: str


def to_strict_audit_assignment_view(item: StrictAuditAssignment) -> StrictAuditAssignmentView:
    return StrictAuditAssignmentView(
        code_text=item.code,
        title=truncate(item.title, 40),
        ends_at=str(item.ends_at),
        unit=item.unit,
        drift=format(item.drift, ".2f"),
        pinned_text=f"{item.pinned}",
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_audit_assignment_views(items: list[StrictAuditAssignment]) -> list[StrictAuditAssignmentView]:
    views: list[StrictAuditAssignmentView] = []
    for item in items:
        views.append(to_strict_audit_assignment_view(item))
    return views


def sum_strict_audit_assignment_view(view: StrictAuditAssignmentView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_drift = float(view.drift)
    parsed_score = float(view.score_text)
    return float(parsed_ends_at) + parsed_drift + parsed_score


@dataclass
class StrictAuditAssignmentReport:
    """Totals of strict audit assignments by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_strict_audit_assignment_report(
    title: str,
    items: list[StrictAuditAssignment],
    clock: Clock,
) -> StrictAuditAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictAuditAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictAuditAssignmentWorkflow:
    """Moves strict audit assignments through their life cycle and keeps a journal of what it did."""

    store: StrictAuditAssignmentStore
    validator: StrictAuditAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict audit assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictAuditAssignmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict audit assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictAuditAssignmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_strict_audit_assignment_workflow(
    store: StrictAuditAssignmentStore,
    clock: Clock,
) -> StrictAuditAssignmentWorkflow:
    return StrictAuditAssignmentWorkflow(
        store=store,
        validator=default_strict_audit_assignment_validator(),
        clock=clock,
        journal=[],
    )


def strict_audit_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def strict_audit_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
