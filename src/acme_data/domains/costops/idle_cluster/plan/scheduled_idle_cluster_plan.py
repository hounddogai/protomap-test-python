"""Scheduled idle cluster plans: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledIdleClusterPlanStatus(StrEnum):
    """Where a scheduled idle cluster plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledIdleClusterPlan:
    """A scheduled idle cluster plan as the idle cluster team keeps it."""

    code: str
    label: str
    window_days: int
    feature_name: str
    margin: float
    schema_version: int
    status: ScheduledIdleClusterPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterPlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterPlanStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterPlanStatus.DRAFT:
                return next_ == ScheduledIdleClusterPlanStatus.PENDING
            case ScheduledIdleClusterPlanStatus.PENDING:
                match next_:
                    case ScheduledIdleClusterPlanStatus.SUSPENDED | ScheduledIdleClusterPlanStatus.CLOSED:
                        return True
                return False
            case ScheduledIdleClusterPlanStatus.ACTIVE:
                match next_:
                    case ScheduledIdleClusterPlanStatus.SUSPENDED | ScheduledIdleClusterPlanStatus.CLOSED:
                        return True
                return False
            case ScheduledIdleClusterPlanStatus.SUSPENDED:
                return next_ == ScheduledIdleClusterPlanStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledIdleClusterPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'scheduled idle cluster plan'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.window_days) * self.margin, 2)

    def copy(self) -> ScheduledIdleClusterPlan:
        return ScheduledIdleClusterPlan(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            feature_name=self.feature_name,
            margin=self.margin,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_idle_cluster_plan(code: str, label: str) -> ScheduledIdleClusterPlan:
    """Starts a scheduled idle cluster plan in status draft."""
    return ScheduledIdleClusterPlan(
        code=code,
        label=label,
        window_days=0,
        feature_name="",
        margin=0.0,
        schema_version=0,
        status=ScheduledIdleClusterPlanStatus.DRAFT,
    )


class ScheduledIdleClusterPlanRule(Protocol):
    """A rule a scheduled idle cluster plan must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIdleClusterPlan) -> list[str]: ...


@dataclass
class ScheduledIdleClusterPlanMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledIdleClusterPlan) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ScheduledIdleClusterPlanFeatureNameLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterPlan) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterPlanRequiredLabelRule:
    message: str

    def check(self, item: ScheduledIdleClusterPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIdleClusterPlanValidator:
    """Runs every rule of a scheduled idle cluster plan."""

    rules: list[ScheduledIdleClusterPlanRule]

    def validate(self, item: ScheduledIdleClusterPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIdleClusterPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIdleClusterPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_idle_cluster_plan_validator() -> ScheduledIdleClusterPlanValidator:
    return ScheduledIdleClusterPlanValidator(
        rules=[ScheduledIdleClusterPlanMarginRangeRule(min=4.9, max=4512.7), ScheduledIdleClusterPlanFeatureNameLengthRule(max_length=32), ScheduledIdleClusterPlanRequiredLabelRule(message="scheduled idle cluster plan needs a value")],
    )


def scheduled_idle_cluster_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97667.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97667.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_idle_cluster_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
