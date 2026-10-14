"""Weighted training run budgets: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.allocation.adaptive_deployment_milestone import AdaptiveDeploymentMilestone
from acme_data.domains.mlops.deployment.allocation.rolling_deployment_allocation import (
    rolling_deployment_allocation_weight,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedTrainingRunBudgetStatus(StrEnum):
    """Where a weighted training run budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedTrainingRunBudget:
    """One weighted training run budget, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    rate: float
    updated_at: int
    column: str
    sequence: int
    unit: str
    active: bool
    status: WeightedTrainingRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTrainingRunBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedTrainingRunBudgetStatus) -> bool:
        match self.status:
            case WeightedTrainingRunBudgetStatus.PROPOSED:
                match next_:
                    case WeightedTrainingRunBudgetStatus.APPROVED | WeightedTrainingRunBudgetStatus.WITHDRAWN:
                        return True
                return False
            case WeightedTrainingRunBudgetStatus.APPROVED:
                return next_ == WeightedTrainingRunBudgetStatus.REJECTED or next_ == WeightedTrainingRunBudgetStatus.WITHDRAWN
            case WeightedTrainingRunBudgetStatus.REJECTED:
                match next_:
                    case WeightedTrainingRunBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedTrainingRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted training run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(self.rate + float(self.sequence), 2)

    def copy(self) -> WeightedTrainingRunBudget:
        return WeightedTrainingRunBudget(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            rate=self.rate,
            updated_at=self.updated_at,
            column=self.column,
            sequence=self.sequence,
            unit=self.unit,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_training_run_budget(code: str, title: str) -> WeightedTrainingRunBudget:
    """Starts a weighted training run budget in status proposed."""
    return WeightedTrainingRunBudget(
        code=code,
        title=title,
        dataset_id="",
        rate=0.0,
        updated_at=0,
        column="",
        sequence=0,
        unit="",
        active=False,
        status=WeightedTrainingRunBudgetStatus.PROPOSED,
    )


class WeightedTrainingRunBudgetRule(Protocol):
    """A rule a weighted training run budget must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTrainingRunBudget) -> list[str]: ...


@dataclass
class WeightedTrainingRunBudgetActiveGuardRule:
    limit: float

    def check(self, item: WeightedTrainingRunBudget) -> list[str]:
        if item.active and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while active"]
        return []


@dataclass
class WeightedTrainingRunBudgetCodeLengthRule:
    max_length: int

    def check(self, item: WeightedTrainingRunBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTrainingRunBudgetRequiredColumnRule:
    message: str

    def check(self, item: WeightedTrainingRunBudget) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTrainingRunBudgetRequiredCodeRule:
    message: str

    def check(self, item: WeightedTrainingRunBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTrainingRunBudgetUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedTrainingRunBudget) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedTrainingRunBudgetValidator:
    """Runs every rule of a weighted training run budget."""

    rules: list[WeightedTrainingRunBudgetRule]

    def validate(self, item: WeightedTrainingRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedTrainingRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTrainingRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_training_run_budget_validator() -> WeightedTrainingRunBudgetValidator:
    return WeightedTrainingRunBudgetValidator(
        rules=[WeightedTrainingRunBudgetActiveGuardRule(limit=0.4), WeightedTrainingRunBudgetCodeLengthRule(max_length=86400), WeightedTrainingRunBudgetRequiredColumnRule(message="weighted training run budget needs a value"), WeightedTrainingRunBudgetRequiredCodeRule(message="weighted training run budget needs a value"), WeightedTrainingRunBudgetUpdatedAtRangeRule(min=64, max=255)],
    )


def weighted_training_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def weighted_training_run_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_weighted_training_run_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-training-run-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_training_run_budget_code(code: str) -> str:
    """Puts a weighted training run budget code in its canonical WTRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WTRB-"):
        return clean
    return f"WTRB-{clean.replace(' ', '-')}"


def summarize_adaptive_deployment_milestones_for_budget(
    items: list[AdaptiveDeploymentMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_training_run_budgets_from_milestone(
    items: list[AdaptiveDeploymentMilestone],
) -> list[WeightedTrainingRunBudget]:
    out: list[WeightedTrainingRunBudget] = []
    for item in items:
        derived = new_weighted_training_run_budget(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_weighted_training_run_budget(item: WeightedTrainingRunBudget) -> float:
    return rolling_deployment_allocation_weight(7, True)
