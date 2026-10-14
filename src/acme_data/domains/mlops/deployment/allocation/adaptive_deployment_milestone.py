"""Adaptive deployment milestones: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveDeploymentMilestoneStatus(StrEnum):
    """Where a adaptive deployment milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveDeploymentMilestone:
    """A adaptive deployment milestone as the deployment team keeps it."""

    code: str
    label: str
    partition: str
    source: str
    starts_at: int
    segment: str
    external_ref: str
    status: AdaptiveDeploymentMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeploymentMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeploymentMilestoneStatus) -> bool:
        match self.status:
            case AdaptiveDeploymentMilestoneStatus.DRAFT:
                match next_:
                    case AdaptiveDeploymentMilestoneStatus.ACTIVE | AdaptiveDeploymentMilestoneStatus.CLOSED:
                        return True
                return False
            case AdaptiveDeploymentMilestoneStatus.PENDING:
                return next_ == AdaptiveDeploymentMilestoneStatus.SUSPENDED or next_ == AdaptiveDeploymentMilestoneStatus.CLOSED
            case AdaptiveDeploymentMilestoneStatus.ACTIVE:
                match next_:
                    case AdaptiveDeploymentMilestoneStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveDeploymentMilestoneStatus.SUSPENDED:
                return next_ == AdaptiveDeploymentMilestoneStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveDeploymentMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive deployment milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive deployment milestone'} {self.code}"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> AdaptiveDeploymentMilestone:
        return AdaptiveDeploymentMilestone(
            code=self.code,
            label=self.label,
            partition=self.partition,
            source=self.source,
            starts_at=self.starts_at,
            segment=self.segment,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_adaptive_deployment_milestone(code: str, label: str) -> AdaptiveDeploymentMilestone:
    """Starts a adaptive deployment milestone in status draft."""
    return AdaptiveDeploymentMilestone(
        code=code,
        label=label,
        partition="",
        source="",
        starts_at=0,
        segment="",
        external_ref="",
        status=AdaptiveDeploymentMilestoneStatus.DRAFT,
    )


class AdaptiveDeploymentMilestoneRule(Protocol):
    """A rule a adaptive deployment milestone must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDeploymentMilestone) -> list[str]: ...


@dataclass
class AdaptiveDeploymentMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveDeploymentMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveDeploymentMilestoneRequiredPartitionRule:
    message: str

    def check(self, item: AdaptiveDeploymentMilestone) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeploymentMilestoneRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveDeploymentMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveDeploymentMilestoneValidator:
    """Runs every rule of a adaptive deployment milestone."""

    rules: list[AdaptiveDeploymentMilestoneRule]

    def validate(self, item: AdaptiveDeploymentMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDeploymentMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDeploymentMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_deployment_milestone_validator() -> AdaptiveDeploymentMilestoneValidator:
    return AdaptiveDeploymentMilestoneValidator(
        rules=[AdaptiveDeploymentMilestoneCodePrefixRule(prefix="REF"), AdaptiveDeploymentMilestoneRequiredPartitionRule(message="adaptive deployment milestone needs a value"), AdaptiveDeploymentMilestoneRequiredCodeRule(message="adaptive deployment milestone needs this field")],
    )


class AdaptiveDeploymentMilestoneModifier(Protocol):
    """One step of the adaptive deployment milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDeploymentMilestone, value: float) -> float: ...


@dataclass
class MinimumAdaptiveDeploymentMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveDeploymentMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveDeploymentMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveDeploymentMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveDeploymentMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveDeploymentMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveDeploymentMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveDeploymentMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveDeploymentMilestoneEngine:
    """Runs the adaptive deployment milestone steps in order and keeps a trace of each."""

    steps: list[AdaptiveDeploymentMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveDeploymentMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDeploymentMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_deployment_milestone_engine(flags: Registry) -> AdaptiveDeploymentMilestoneEngine:
    return AdaptiveDeploymentMilestoneEngine(
        steps=[MinimumAdaptiveDeploymentMilestoneAdjuster(minimum=44.3), FlaggedAdaptiveDeploymentMilestoneAdjuster(flags=flags, flag="adaptive-deployment-milestone-default", percent=3.2), RoundingAdaptiveDeploymentMilestoneAdjuster(step=0.1), CapAdaptiveDeploymentMilestoneAdjuster(cap=4385.0)],
        trace=[],
        floor=0.2,
        ceiling=39723.6,
    )


@dataclass
class AdaptiveDeploymentMilestoneReport:
    """Totals of adaptive deployment milestones by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_adaptive_deployment_milestone_report(
    title: str,
    items: list[AdaptiveDeploymentMilestone],
    clock: Clock,
) -> AdaptiveDeploymentMilestoneReport:
    groups: dict[str, list[AdaptiveDeploymentMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveDeploymentMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveDeploymentMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_deployment_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_deployment_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def adaptive_deployment_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
