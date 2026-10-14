"""Deployment assignments: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.manifests.training_run_group import TrainingRunGroup
from acme_data.domains.mlops.training_run.manifests.training_run_schedule import training_run_schedule_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentAssignmentStatus(StrEnum):
    """Where a deployment assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentAssignment:
    """A deployment assignment as the deployment team keeps it."""

    code: str
    label: str
    active: bool
    archived: bool
    tags: list[str]
    owner_id: str
    amount: float
    status: DeploymentAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentAssignmentStatus) -> bool:
        match self.status:
            case DeploymentAssignmentStatus.NEW:
                return next_ == DeploymentAssignmentStatus.RUNNING or next_ == DeploymentAssignmentStatus.FAILED
            case DeploymentAssignmentStatus.QUEUED:
                match next_:
                    case DeploymentAssignmentStatus.DONE | DeploymentAssignmentStatus.FAILED:
                        return True
                return False
            case DeploymentAssignmentStatus.RUNNING:
                match next_:
                    case DeploymentAssignmentStatus.FAILED:
                        return True
                return False
            case DeploymentAssignmentStatus.DONE:
                return next_ == DeploymentAssignmentStatus.FAILED
        return False

    def move_to(self, next_: DeploymentAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> DeploymentAssignment:
        return DeploymentAssignment(
            code=self.code,
            label=self.label,
            active=self.active,
            archived=self.archived,
            tags=self.tags,
            owner_id=self.owner_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_deployment_assignment(code: str, label: str) -> DeploymentAssignment:
    """Starts a deployment assignment in status new."""
    return DeploymentAssignment(
        code=code,
        label=label,
        active=False,
        archived=False,
        tags=[],
        owner_id="",
        amount=0.0,
        status=DeploymentAssignmentStatus.NEW,
    )


class DeploymentAssignmentRule(Protocol):
    """A rule a deployment assignment must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentAssignment) -> list[str]: ...


@dataclass
class DeploymentAssignmentActiveGuardRule:
    limit: float

    def check(self, item: DeploymentAssignment) -> list[str]:
        if item.active and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while active"]
        return []


@dataclass
class DeploymentAssignmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DeploymentAssignment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DeploymentAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentAssignmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentAssignment) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentAssignmentRequiredCodeRule:
    message: str

    def check(self, item: DeploymentAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentAssignmentValidator:
    """Runs every rule of a deployment assignment."""

    rules: list[DeploymentAssignmentRule]

    def validate(self, item: DeploymentAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_assignment_validator() -> DeploymentAssignmentValidator:
    return DeploymentAssignmentValidator(
        rules=[DeploymentAssignmentActiveGuardRule(limit=7.3), DeploymentAssignmentTagsLimitRule(max_count=86400, banned=[]), DeploymentAssignmentCodeLengthRule(max_length=16), DeploymentAssignmentAmountRangeRule(min=2.7, max=993.4), DeploymentAssignmentRequiredCodeRule(message="deployment assignment needs an entry")],
    )


@dataclass
class DeploymentAssignmentView:
    """How screens and exports show a deployment assignment."""

    code: str
    label: str
    active: str
    archived: str
    owner_id: str
    amount: str
    status_label: str


def to_deployment_assignment_view(item: DeploymentAssignment) -> DeploymentAssignmentView:
    return DeploymentAssignmentView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 120),
        active=f"{item.active}",
        archived=f"{item.archived}",
        owner_id=truncate(item.owner_id, 120),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_assignment_views(items: list[DeploymentAssignment]) -> list[DeploymentAssignmentView]:
    views: list[DeploymentAssignmentView] = []
    for item in items:
        views.append(to_deployment_assignment_view(item))
    return views


def sum_deployment_assignment_view(view: DeploymentAssignmentView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class DeploymentAssignmentReport:
    """Totals of deployment assignments by label."""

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


def build_deployment_assignment_report(
    title: str,
    items: list[DeploymentAssignment],
    clock: Clock,
) -> DeploymentAssignmentReport:
    groups: dict[str, list[DeploymentAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return DeploymentAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_deployment_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_deployment_assignment(score: float) -> str:
    """Names the band a deployment assignment score falls in."""
    if score < 7.1:
        return "critical"
    if score < 61.2:
        return "medium"
    return "minimal"


def deployment_assignment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def deployment_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22174.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22174.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_training_run_groups_for_assignment(items: list[TrainingRunGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_deployment_assignments_from_group(items: list[TrainingRunGroup]) -> list[DeploymentAssignment]:
    out: list[DeploymentAssignment] = []
    for item in items:
        derived = new_deployment_assignment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_deployment_assignment(item: DeploymentAssignment) -> str:
    return training_run_schedule_bucket(item.measured_value())
