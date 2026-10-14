"""Scheduled training run budgets: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_rollup.global_deployment_segment import (
    global_deployment_segment_weight,
)
from acme_data.domains.mlops.deployment.deployment_rollup.strict_deployment_rollup import StrictDeploymentRollup
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ScheduledTrainingRunBudgetStatus(StrEnum):
    """Where a scheduled training run budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledTrainingRunBudget:
    """A scheduled training run budget. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    ends_at: int
    external_ref: str
    status: ScheduledTrainingRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTrainingRunBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTrainingRunBudgetStatus) -> bool:
        match self.status:
            case ScheduledTrainingRunBudgetStatus.OPEN:
                return next_ == ScheduledTrainingRunBudgetStatus.IN_REVIEW or next_ == ScheduledTrainingRunBudgetStatus.RESOLVED
            case ScheduledTrainingRunBudgetStatus.IN_REVIEW:
                match next_:
                    case ScheduledTrainingRunBudgetStatus.RESOLVED:
                        return True
                return False
            case ScheduledTrainingRunBudgetStatus.RESOLVED:
                match next_:
                    case ScheduledTrainingRunBudgetStatus.ARCHIVED:
                        return True
                return False
            case ScheduledTrainingRunBudgetStatus.REOPENED:
                return next_ == ScheduledTrainingRunBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledTrainingRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled training run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled training run budget'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.threshold * float(self.ends_at), 2)

    def copy(self) -> ScheduledTrainingRunBudget:
        return ScheduledTrainingRunBudget(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_training_run_budget(code: str, title: str) -> ScheduledTrainingRunBudget:
    """Starts a scheduled training run budget in status open."""
    return ScheduledTrainingRunBudget(
        code=code,
        title=title,
        threshold=0.0,
        ends_at=0,
        external_ref="",
        status=ScheduledTrainingRunBudgetStatus.OPEN,
    )


class ScheduledTrainingRunBudgetRule(Protocol):
    """A rule a scheduled training run budget must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTrainingRunBudget) -> list[str]: ...


@dataclass
class ScheduledTrainingRunBudgetRequiredExternalRefRule:
    message: str

    def check(self, item: ScheduledTrainingRunBudget) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTrainingRunBudgetCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledTrainingRunBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledTrainingRunBudgetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledTrainingRunBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class ScheduledTrainingRunBudgetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledTrainingRunBudget) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledTrainingRunBudgetValidator:
    """Runs every rule of a scheduled training run budget."""

    rules: list[ScheduledTrainingRunBudgetRule]

    def validate(self, item: ScheduledTrainingRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledTrainingRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTrainingRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_training_run_budget_validator() -> ScheduledTrainingRunBudgetValidator:
    return ScheduledTrainingRunBudgetValidator(
        rules=[ScheduledTrainingRunBudgetRequiredExternalRefRule(message="scheduled training run budget needs this field"), ScheduledTrainingRunBudgetCodeLengthRule(max_length=16), ScheduledTrainingRunBudgetAllowedTitleRule(allowed=["weighted", "tiered", "fallback"]), ScheduledTrainingRunBudgetEndsAtRangeRule(min=16, max=3600)],
    )


class ScheduledTrainingRunBudgetFactor(Protocol):
    """One step of the scheduled training run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledTrainingRunBudget, value: float) -> float: ...


@dataclass
class MinimumScheduledTrainingRunBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledTrainingRunBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledTrainingRunBudgetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledTrainingRunBudget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledTrainingRunBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledTrainingRunBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledTrainingRunBudgetThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ScheduledTrainingRunBudget, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class ScheduledTrainingRunBudgetEngine:
    """Runs the scheduled training run budget steps in order and keeps a trace of each."""

    steps: list[ScheduledTrainingRunBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledTrainingRunBudget) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledTrainingRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_training_run_budget_engine(flags: Registry) -> ScheduledTrainingRunBudgetEngine:
    return ScheduledTrainingRunBudgetEngine(
        steps=[MinimumScheduledTrainingRunBudgetAdjuster(minimum=3.4), CapScheduledTrainingRunBudgetAdjuster(cap=47002.0), FlaggedScheduledTrainingRunBudgetAdjuster(flags=flags, flag="scheduled-training-run-budget-default", percent=8.5), ScheduledTrainingRunBudgetThresholdOffsetAdjuster(weight=1.7)],
        trace=[],
        floor=1.5,
        ceiling=19983.4,
    )


def scheduled_training_run_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_training_run_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22151.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22151.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_deployment_rollups_for_budget(items: list[StrictDeploymentRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_scheduled_training_run_budgets_from_rollup(
    items: list[StrictDeploymentRollup],
) -> list[ScheduledTrainingRunBudget]:
    out: list[ScheduledTrainingRunBudget] = []
    for item in items:
        derived = new_scheduled_training_run_budget(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_scheduled_training_run_budget(item: ScheduledTrainingRunBudget) -> float:
    return global_deployment_segment_weight(8, True)
