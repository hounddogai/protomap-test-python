"""Quarantine assignments: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.milestone.check_run_entry import (
    CheckRunEntry,
    normalize_check_run_entry_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class QuarantineAssignmentStatus(StrEnum):
    """Where a quarantine assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class QuarantineAssignment:
    """One quarantine assignment, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    ceiling: float
    title: str
    rate: float
    status: QuarantineAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: QuarantineAssignmentStatus) -> bool:
        match self.status:
            case QuarantineAssignmentStatus.NEW:
                return next_ == QuarantineAssignmentStatus.QUEUED
            case QuarantineAssignmentStatus.QUEUED:
                return next_ == QuarantineAssignmentStatus.RUNNING or next_ == QuarantineAssignmentStatus.FAILED
            case QuarantineAssignmentStatus.RUNNING:
                match next_:
                    case QuarantineAssignmentStatus.DONE | QuarantineAssignmentStatus.FAILED:
                        return True
                return False
            case QuarantineAssignmentStatus.DONE:
                return next_ == QuarantineAssignmentStatus.FAILED
        return False

    def move_to(self, next_: QuarantineAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'quarantine assignment'} {self.code}"

    def effective_load(self) -> float:
        return round(self.ceiling - self.rate, 2)

    def copy(self) -> QuarantineAssignment:
        return QuarantineAssignment(
            code=self.code,
            label=self.label,
            revision=self.revision,
            ceiling=self.ceiling,
            title=self.title,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_quarantine_assignment(code: str, label: str) -> QuarantineAssignment:
    """Starts a quarantine assignment in status new."""
    return QuarantineAssignment(
        code=code,
        label=label,
        revision=0,
        ceiling=0.0,
        title="",
        rate=0.0,
        status=QuarantineAssignmentStatus.NEW,
    )


class QuarantineAssignmentRule(Protocol):
    """A rule a quarantine assignment must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineAssignment) -> list[str]: ...


@dataclass
class QuarantineAssignmentRequiredCodeRule:
    message: str

    def check(self, item: QuarantineAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineAssignmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineAssignment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class QuarantineAssignmentValidator:
    """Runs every rule of a quarantine assignment."""

    rules: list[QuarantineAssignmentRule]

    def validate(self, item: QuarantineAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_assignment_validator() -> QuarantineAssignmentValidator:
    return QuarantineAssignmentValidator(
        rules=[QuarantineAssignmentRequiredCodeRule(message="quarantine assignment needs this field"), QuarantineAssignmentCodeLengthRule(max_length=32), QuarantineAssignmentCodePrefixRule(prefix="REF"), QuarantineAssignmentRevisionRangeRule(min=16, max=64)],
    )


@dataclass
class QuarantineAssignmentView:
    """How screens and exports show a quarantine assignment."""

    code: str
    label: str
    revision: str
    ceiling: str
    title: str
    rate: str
    status_label: str


def to_quarantine_assignment_view(item: QuarantineAssignment) -> QuarantineAssignmentView:
    return QuarantineAssignmentView(
        code=item.code,
        label=item.label,
        revision=str(item.revision),
        ceiling=format(item.ceiling, ".2f"),
        title=truncate(item.title, 120),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_assignment_views(items: list[QuarantineAssignment]) -> list[QuarantineAssignmentView]:
    views: list[QuarantineAssignmentView] = []
    for item in items:
        views.append(to_quarantine_assignment_view(item))
    return views


def sum_quarantine_assignment_view(view: QuarantineAssignmentView) -> float:
    parsed_revision = int(view.revision)
    parsed_ceiling = float(view.ceiling)
    parsed_rate = float(view.rate)
    return float(parsed_revision) + parsed_ceiling + parsed_rate


def quarantine_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92886.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92886.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_quarantine_assignment(score: float) -> str:
    """Names the band a quarantine assignment score falls in."""
    if score < 12.1:
        return "elevated"
    if score < 38.6:
        return "low"
    if score < 53.5:
        return "ok"
    if score < 82.4:
        return "minimal"
    return "medium"


def probe_quarantine_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_quarantine_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_check_run_entries_for_assignment(items: list[CheckRunEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_quarantine_assignments_from_entry(items: list[CheckRunEntry]) -> list[QuarantineAssignment]:
    out: list[QuarantineAssignment] = []
    for item in items:
        derived = new_quarantine_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_quarantine_assignment(item: QuarantineAssignment) -> str:
    return normalize_check_run_entry_code(item.code)
