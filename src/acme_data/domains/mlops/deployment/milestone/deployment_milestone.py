"""Deployment milestones: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.request.deployment_request import normalize_deployment_request_code
from acme_data.domains.mlops.deployment.request.pending_deployment_variance import PendingDeploymentVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentMilestoneStatus(StrEnum):
    """Where a deployment milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DeploymentMilestone:
    """A deployment milestone as the deployment team keeps it."""

    code: str
    label: str
    category: str
    segment: str
    expires_at: int
    maximum: float
    unit: str
    schema_version: int
    ratio: float
    window_days: int
    status: DeploymentMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DeploymentMilestoneStatus) -> bool:
        match self.status:
            case DeploymentMilestoneStatus.OPEN:
                return next_ == DeploymentMilestoneStatus.IN_REVIEW or next_ == DeploymentMilestoneStatus.RESOLVED
            case DeploymentMilestoneStatus.IN_REVIEW:
                return next_ == DeploymentMilestoneStatus.REOPENED or next_ == DeploymentMilestoneStatus.ARCHIVED
            case DeploymentMilestoneStatus.RESOLVED:
                return next_ == DeploymentMilestoneStatus.REOPENED
            case DeploymentMilestoneStatus.REOPENED:
                match next_:
                    case DeploymentMilestoneStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(self.ratio * float(self.window_days), 2)

    def copy(self) -> DeploymentMilestone:
        return DeploymentMilestone(
            code=self.code,
            label=self.label,
            category=self.category,
            segment=self.segment,
            expires_at=self.expires_at,
            maximum=self.maximum,
            unit=self.unit,
            schema_version=self.schema_version,
            ratio=self.ratio,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_deployment_milestone(code: str, label: str) -> DeploymentMilestone:
    """Starts a deployment milestone in status open."""
    return DeploymentMilestone(
        code=code,
        label=label,
        category="",
        segment="",
        expires_at=0,
        maximum=0.0,
        unit="",
        schema_version=0,
        ratio=0.0,
        window_days=0,
        status=DeploymentMilestoneStatus.OPEN,
    )


class DeploymentMilestoneRule(Protocol):
    """A rule a deployment milestone must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentMilestone) -> list[str]: ...


@dataclass
class DeploymentMilestoneRequiredSegmentRule:
    message: str

    def check(self, item: DeploymentMilestone) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentMilestoneAllowedUnitRule:
    allowed: list[str]

    def check(self, item: DeploymentMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is duplicated"]
        return []


@dataclass
class DeploymentMilestoneValidator:
    """Runs every rule of a deployment milestone."""

    rules: list[DeploymentMilestoneRule]

    def validate(self, item: DeploymentMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_milestone_validator() -> DeploymentMilestoneValidator:
    return DeploymentMilestoneValidator(
        rules=[DeploymentMilestoneRequiredSegmentRule(message="deployment milestone needs an entry"), DeploymentMilestoneCodePrefixRule(prefix="X"), DeploymentMilestoneAllowedUnitRule(allowed=["legacy"])],
    )


class DeploymentMilestoneStep(Protocol):
    """One step of the deployment milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentMilestone, value: float) -> float: ...


@dataclass
class RoundingDeploymentMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeploymentMilestoneSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: DeploymentMilestone, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class PercentDeploymentMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeploymentMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeploymentMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentMilestoneEngine:
    """Runs the deployment milestone steps in order and keeps a trace of each."""

    steps: list[DeploymentMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeploymentMilestone) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_deployment_milestone_engine() -> DeploymentMilestoneEngine:
    return DeploymentMilestoneEngine(
        steps=[RoundingDeploymentMilestoneAdjuster(step=5.0), DeploymentMilestoneSchemaVersionOffsetAdjuster(weight=0.15), PercentDeploymentMilestoneAdjuster(percent=-12.6), TieredDeploymentMilestoneAdjuster(bounds=[698.0, 4698.0, 8356.0], rates=[1.17, 0.85, 0.96]), CapDeploymentMilestoneAdjuster(cap=35619.0)],
        trace=[],
        floor=4.0,
        ceiling=21593.2,
    )


@dataclass
class DeploymentMilestoneView:
    """How screens and exports show a deployment milestone."""

    code_text: str
    label_text: str
    category_text: str
    segment: str
    expires_at: str
    maximum_text: str
    unit: str
    schema_version: str
    ratio: str
    window_days: str
    status_label: str


def to_deployment_milestone_view(item: DeploymentMilestone) -> DeploymentMilestoneView:
    return DeploymentMilestoneView(
        code_text=truncate(item.code, 40),
        label_text=item.label,
        category_text=item.category,
        segment=truncate(item.segment, 40),
        expires_at=str(item.expires_at),
        maximum_text=format(item.maximum, ".2f"),
        unit=truncate(item.unit, 64),
        schema_version=str(item.schema_version),
        ratio=format(item.ratio, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_milestone_views(items: list[DeploymentMilestone]) -> list[DeploymentMilestoneView]:
    views: list[DeploymentMilestoneView] = []
    for item in items:
        views.append(to_deployment_milestone_view(item))
    return views


def sum_deployment_milestone_view(view: DeploymentMilestoneView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_maximum = float(view.maximum_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_expires_at) + parsed_maximum + float(parsed_schema_version)


@dataclass
class DeploymentMilestoneReport:
    """Totals of deployment milestones by category."""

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


def build_deployment_milestone_report(
    title: str,
    items: list[DeploymentMilestone],
    clock: Clock,
) -> DeploymentMilestoneReport:
    groups: dict[str, list[DeploymentMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return DeploymentMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_deployment_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def deployment_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30094.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30094.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_deployment_variances_for_milestone(
    items: list[PendingDeploymentVariance],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_deployment_milestones_from_variance(items: list[PendingDeploymentVariance]) -> list[DeploymentMilestone]:
    out: list[DeploymentMilestone] = []
    for item in items:
        derived = new_deployment_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def project_deployment_milestone(item: DeploymentMilestone) -> str:
    return normalize_deployment_request_code(item.code)
