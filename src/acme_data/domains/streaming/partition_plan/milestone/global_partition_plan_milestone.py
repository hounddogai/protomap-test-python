"""Global partition plan milestones: the record, its validation rules, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.proposal.rolling_topic_preference import (
    RollingTopicPreference,
    rolling_topic_preference_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalPartitionPlanMilestoneStatus(StrEnum):
    """Where a global partition plan milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalPartitionPlanMilestone:
    """A global partition plan milestone. Its code is unique within a tenant."""

    code: str
    name: str
    category: str
    column: str
    version: int
    status: GlobalPartitionPlanMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPartitionPlanMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalPartitionPlanMilestoneStatus) -> bool:
        match self.status:
            case GlobalPartitionPlanMilestoneStatus.NEW:
                match next_:
                    case GlobalPartitionPlanMilestoneStatus.DONE:
                        return True
                return False
            case GlobalPartitionPlanMilestoneStatus.QUEUED:
                match next_:
                    case GlobalPartitionPlanMilestoneStatus.DONE | GlobalPartitionPlanMilestoneStatus.FAILED:
                        return True
                return False
            case GlobalPartitionPlanMilestoneStatus.RUNNING:
                return next_ == GlobalPartitionPlanMilestoneStatus.FAILED
            case GlobalPartitionPlanMilestoneStatus.DONE:
                match next_:
                    case GlobalPartitionPlanMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalPartitionPlanMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global partition plan milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'global partition plan milestone'} {self.code}"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> GlobalPartitionPlanMilestone:
        return GlobalPartitionPlanMilestone(
            code=self.code,
            name=self.name,
            category=self.category,
            column=self.column,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_partition_plan_milestone(code: str, name: str) -> GlobalPartitionPlanMilestone:
    """Starts a global partition plan milestone in status new."""
    return GlobalPartitionPlanMilestone(
        code=code,
        name=name,
        category="",
        column="",
        version=0,
        status=GlobalPartitionPlanMilestoneStatus.NEW,
    )


class GlobalPartitionPlanMilestoneRule(Protocol):
    """A rule a global partition plan milestone must pass. Check returns its problems, or none."""

    def check(self, item: GlobalPartitionPlanMilestone) -> list[str]: ...


@dataclass
class GlobalPartitionPlanMilestoneAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: GlobalPartitionPlanMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is out of range"]
        return []


@dataclass
class GlobalPartitionPlanMilestoneRequiredCodeRule:
    message: str

    def check(self, item: GlobalPartitionPlanMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalPartitionPlanMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: GlobalPartitionPlanMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalPartitionPlanMilestoneRequiredNameRule:
    message: str

    def check(self, item: GlobalPartitionPlanMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalPartitionPlanMilestoneNameLengthRule:
    max_length: int

    def check(self, item: GlobalPartitionPlanMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPartitionPlanMilestoneVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalPartitionPlanMilestone) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalPartitionPlanMilestoneValidator:
    """Runs every rule of a global partition plan milestone."""

    rules: list[GlobalPartitionPlanMilestoneRule]

    def validate(self, item: GlobalPartitionPlanMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalPartitionPlanMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalPartitionPlanMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_partition_plan_milestone_validator() -> GlobalPartitionPlanMilestoneValidator:
    return GlobalPartitionPlanMilestoneValidator(
        rules=[GlobalPartitionPlanMilestoneAllowedCategoryRule(allowed=[]), GlobalPartitionPlanMilestoneRequiredCodeRule(message="global partition plan milestone needs this field"), GlobalPartitionPlanMilestoneCodePrefixRule(prefix="X"), GlobalPartitionPlanMilestoneRequiredNameRule(message="global partition plan milestone needs a value"), GlobalPartitionPlanMilestoneNameLengthRule(max_length=32), GlobalPartitionPlanMilestoneVersionRangeRule(min=32, max=86400)],
    )


@dataclass
class GlobalPartitionPlanMilestoneView:
    """How screens and exports show a global partition plan milestone."""

    code: str
    name: str
    category: str
    column: str
    version: str
    status_label: str


def to_global_partition_plan_milestone_view(item: GlobalPartitionPlanMilestone) -> GlobalPartitionPlanMilestoneView:
    return GlobalPartitionPlanMilestoneView(
        code=item.code,
        name=truncate(item.name, 80),
        category=item.category,
        column=item.column,
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_global_partition_plan_milestone_views(
    items: list[GlobalPartitionPlanMilestone],
) -> list[GlobalPartitionPlanMilestoneView]:
    views: list[GlobalPartitionPlanMilestoneView] = []
    for item in items:
        views.append(to_global_partition_plan_milestone_view(item))
    return views


def sum_global_partition_plan_milestone_view(view: GlobalPartitionPlanMilestoneView) -> float:
    parsed_version = int(view.version)
    return float(parsed_version)


@dataclass
class GlobalPartitionPlanMilestoneReport:
    """Totals of global partition plan milestones by category."""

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


def build_global_partition_plan_milestone_report(
    title: str,
    items: list[GlobalPartitionPlanMilestone],
    clock: Clock,
) -> GlobalPartitionPlanMilestoneReport:
    groups: dict[str, list[GlobalPartitionPlanMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalPartitionPlanMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return GlobalPartitionPlanMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_partition_plan_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def global_partition_plan_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49705.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49705.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_topic_preferences_for_milestone(items: list[RollingTopicPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_global_partition_plan_milestones_from_preference(
    items: list[RollingTopicPreference],
) -> list[GlobalPartitionPlanMilestone]:
    out: list[GlobalPartitionPlanMilestone] = []
    for item in items:
        derived = new_global_partition_plan_milestone(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_global_partition_plan_milestone(item: GlobalPartitionPlanMilestone) -> str:
    return rolling_topic_preference_bucket(item.measured_value())
