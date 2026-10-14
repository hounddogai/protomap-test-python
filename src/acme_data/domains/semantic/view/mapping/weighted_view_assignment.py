"""Weighted view assignments: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.digest.join_path_digest import join_path_digest_bucket
from acme_data.domains.semantic.join_path.digest.join_path_group import JoinPathGroup
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class WeightedViewAssignmentStatus(StrEnum):
    """Where a weighted view assignment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedViewAssignment:
    """One weighted view assignment, with what the planners need to act on it."""

    code: str
    name: str
    accuracy: float
    duration_minutes: int
    budget: float
    null_ratio: float
    freshness_hours: int
    description: str
    window_days: int
    margin: float
    status: WeightedViewAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedViewAssignmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedViewAssignmentStatus) -> bool:
        match self.status:
            case WeightedViewAssignmentStatus.REQUESTED:
                return next_ == WeightedViewAssignmentStatus.GRANTED or next_ == WeightedViewAssignmentStatus.EXPIRED
            case WeightedViewAssignmentStatus.GRANTED:
                return next_ == WeightedViewAssignmentStatus.REVOKED or next_ == WeightedViewAssignmentStatus.EXPIRED
            case WeightedViewAssignmentStatus.REVOKED:
                match next_:
                    case WeightedViewAssignmentStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedViewAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted view assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(float(self.duration_minutes) * self.budget, 2)

    def copy(self) -> WeightedViewAssignment:
        return WeightedViewAssignment(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            duration_minutes=self.duration_minutes,
            budget=self.budget,
            null_ratio=self.null_ratio,
            freshness_hours=self.freshness_hours,
            description=self.description,
            window_days=self.window_days,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_view_assignment(code: str, name: str) -> WeightedViewAssignment:
    """Starts a weighted view assignment in status requested."""
    return WeightedViewAssignment(
        code=code,
        name=name,
        accuracy=0.0,
        duration_minutes=0,
        budget=0.0,
        null_ratio=0.0,
        freshness_hours=0,
        description="",
        window_days=0,
        margin=0.0,
        status=WeightedViewAssignmentStatus.REQUESTED,
    )


class WeightedViewAssignmentRule(Protocol):
    """A rule a weighted view assignment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedViewAssignment) -> list[str]: ...


@dataclass
class WeightedViewAssignmentDescriptionLengthRule:
    max_length: int

    def check(self, item: WeightedViewAssignment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedViewAssignmentRequiredCodeRule:
    message: str

    def check(self, item: WeightedViewAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewAssignmentRequiredDescriptionRule:
    message: str

    def check(self, item: WeightedViewAssignment) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedViewAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class WeightedViewAssignmentRequiredNameRule:
    message: str

    def check(self, item: WeightedViewAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedViewAssignmentValidator:
    """Runs every rule of a weighted view assignment."""

    rules: list[WeightedViewAssignmentRule]

    def validate(self, item: WeightedViewAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedViewAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedViewAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_view_assignment_validator() -> WeightedViewAssignmentValidator:
    return WeightedViewAssignmentValidator(
        rules=[WeightedViewAssignmentDescriptionLengthRule(max_length=1000), WeightedViewAssignmentRequiredCodeRule(message="weighted view assignment needs an entry"), WeightedViewAssignmentRequiredDescriptionRule(message="weighted view assignment needs this field"), WeightedViewAssignmentAllowedCodeRule(allowed=["pending", "manual", "manual"]), WeightedViewAssignmentRequiredNameRule(message="weighted view assignment needs a value")],
    )


@dataclass
class WeightedViewAssignmentView:
    """How screens and exports show a weighted view assignment."""

    code: str
    name_text: str
    accuracy: str
    duration_minutes: str
    budget_text: str
    null_ratio: str
    freshness_hours: str
    description: str
    window_days_text: str
    margin_text: str
    status_label: str


def to_weighted_view_assignment_view(item: WeightedViewAssignment) -> WeightedViewAssignmentView:
    return WeightedViewAssignmentView(
        code=item.code,
        name_text=item.name,
        accuracy=format(item.accuracy, ".2f"),
        duration_minutes=str(item.duration_minutes),
        budget_text=format(item.budget, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        description=item.description,
        window_days_text=str(item.window_days),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_view_assignment_views(items: list[WeightedViewAssignment]) -> list[WeightedViewAssignmentView]:
    views: list[WeightedViewAssignmentView] = []
    for item in items:
        views.append(to_weighted_view_assignment_view(item))
    return views


def sum_weighted_view_assignment_view(view: WeightedViewAssignmentView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_budget = float(view.budget_text)
    return parsed_accuracy + float(parsed_duration_minutes) + parsed_budget


def merge_weighted_view_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_view_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_view_assignment_code(code: str) -> str:
    """Puts a weighted view assignment code in its canonical WVA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WVA-"):
        return clean
    return f"WVA-{clean.replace(' ', '-')}"


def weighted_view_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_join_path_groups_for_assignment(items: list[JoinPathGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_view_assignments_from_group(items: list[JoinPathGroup]) -> list[WeightedViewAssignment]:
    out: list[WeightedViewAssignment] = []
    for item in items:
        derived = new_weighted_view_assignment(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_weighted_view_assignment(item: WeightedViewAssignment) -> str:
    return join_path_digest_bucket(item.net_load())
