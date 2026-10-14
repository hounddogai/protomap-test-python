"""Fallback idle cluster assignments: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class FallbackIdleClusterAssignmentStatus(StrEnum):
    """Where a fallback idle cluster assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackIdleClusterAssignment:
    """A fallback idle cluster assignment as the idle cluster team keeps it."""

    code: str
    name: str
    title: str
    revision: int
    partition: str
    ends_at: int
    model_id: str
    tags: list[str]
    null_ratio: float
    archived: bool
    notes: str
    status: FallbackIdleClusterAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackIdleClusterAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackIdleClusterAssignmentStatus) -> bool:
        match self.status:
            case FallbackIdleClusterAssignmentStatus.NEW:
                match next_:
                    case FallbackIdleClusterAssignmentStatus.QUEUED:
                        return True
                return False
            case FallbackIdleClusterAssignmentStatus.QUEUED:
                match next_:
                    case FallbackIdleClusterAssignmentStatus.RUNNING | FallbackIdleClusterAssignmentStatus.DONE:
                        return True
                return False
            case FallbackIdleClusterAssignmentStatus.RUNNING:
                return next_ == FallbackIdleClusterAssignmentStatus.DONE
            case FallbackIdleClusterAssignmentStatus.DONE:
                return next_ == FallbackIdleClusterAssignmentStatus.FAILED
        return False

    def move_to(self, next_: FallbackIdleClusterAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback idle cluster assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(self.null_ratio - float(self.revision), 2)

    def copy(self) -> FallbackIdleClusterAssignment:
        return FallbackIdleClusterAssignment(
            code=self.code,
            name=self.name,
            title=self.title,
            revision=self.revision,
            partition=self.partition,
            ends_at=self.ends_at,
            model_id=self.model_id,
            tags=self.tags,
            null_ratio=self.null_ratio,
            archived=self.archived,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_idle_cluster_assignment(code: str, name: str) -> FallbackIdleClusterAssignment:
    """Starts a fallback idle cluster assignment in status new."""
    return FallbackIdleClusterAssignment(
        code=code,
        name=name,
        title="",
        revision=0,
        partition="",
        ends_at=0,
        model_id="",
        tags=[],
        null_ratio=0.0,
        archived=False,
        notes="",
        status=FallbackIdleClusterAssignmentStatus.NEW,
    )


class FallbackIdleClusterAssignmentRule(Protocol):
    """A rule a fallback idle cluster assignment must pass. Check returns its problems, or none."""

    def check(self, item: FallbackIdleClusterAssignment) -> list[str]: ...


@dataclass
class FallbackIdleClusterAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: FallbackIdleClusterAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackIdleClusterAssignmentRequiredNameRule:
    message: str

    def check(self, item: FallbackIdleClusterAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackIdleClusterAssignmentEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackIdleClusterAssignment) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackIdleClusterAssignmentArchivedGuardRule:
    limit: int

    def check(self, item: FallbackIdleClusterAssignment) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class FallbackIdleClusterAssignmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackIdleClusterAssignment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class FallbackIdleClusterAssignmentValidator:
    """Runs every rule of a fallback idle cluster assignment."""

    rules: list[FallbackIdleClusterAssignmentRule]

    def validate(self, item: FallbackIdleClusterAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackIdleClusterAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackIdleClusterAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_idle_cluster_assignment_validator() -> FallbackIdleClusterAssignmentValidator:
    return FallbackIdleClusterAssignmentValidator(
        rules=[FallbackIdleClusterAssignmentTitleLengthRule(max_length=1000), FallbackIdleClusterAssignmentRequiredNameRule(message="fallback idle cluster assignment needs this field"), FallbackIdleClusterAssignmentEndsAtRangeRule(min=255, max=3600), FallbackIdleClusterAssignmentArchivedGuardRule(limit=3600), FallbackIdleClusterAssignmentRevisionRangeRule(min=32, max=86400)],
    )


@dataclass
class FallbackIdleClusterAssignmentView:
    """How screens and exports show a fallback idle cluster assignment."""

    code: str
    name: str
    title_text: str
    revision_text: str
    partition: str
    ends_at_text: str
    model_id_text: str
    null_ratio: str
    archived_text: str
    notes: str
    status_label: str


def to_fallback_idle_cluster_assignment_view(
    item: FallbackIdleClusterAssignment,
) -> FallbackIdleClusterAssignmentView:
    return FallbackIdleClusterAssignmentView(
        code=item.code,
        name=item.name,
        title_text=item.title,
        revision_text=str(item.revision),
        partition=item.partition,
        ends_at_text=str(item.ends_at),
        model_id_text=item.model_id,
        null_ratio=format(item.null_ratio, ".2f"),
        archived_text=f"{item.archived}",
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_idle_cluster_assignment_views(
    items: list[FallbackIdleClusterAssignment],
) -> list[FallbackIdleClusterAssignmentView]:
    views: list[FallbackIdleClusterAssignmentView] = []
    for item in items:
        views.append(to_fallback_idle_cluster_assignment_view(item))
    return views


def sum_fallback_idle_cluster_assignment_view(view: FallbackIdleClusterAssignmentView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_ends_at = int(view.ends_at_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_revision) + float(parsed_ends_at) + parsed_null_ratio


def normalize_fallback_idle_cluster_assignment_code(code: str) -> str:
    """Puts a fallback idle cluster assignment code in its canonical FICA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FICA-"):
        return clean
    return f"FICA-{clean.replace(' ', '-')}"


def fallback_idle_cluster_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30566.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30566.0:
            break
        spent += amount
        accepted += 1
    return accepted
