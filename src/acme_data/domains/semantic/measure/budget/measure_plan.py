"""Measure plans: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MeasurePlanStatus(StrEnum):
    """Where a measure plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MeasurePlan:
    """The record of a measure plan and its current status."""

    code: str
    label: str
    updated_at: int
    retries: int
    amount: float
    status: MeasurePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasurePlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MeasurePlanStatus) -> bool:
        match self.status:
            case MeasurePlanStatus.PLANNED:
                return next_ == MeasurePlanStatus.COMPLETED
            case MeasurePlanStatus.SCHEDULED:
                match next_:
                    case MeasurePlanStatus.IN_PROGRESS | MeasurePlanStatus.COMPLETED:
                        return True
                return False
            case MeasurePlanStatus.IN_PROGRESS:
                return next_ == MeasurePlanStatus.COMPLETED or next_ == MeasurePlanStatus.CANCELLED
            case MeasurePlanStatus.COMPLETED:
                match next_:
                    case MeasurePlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasurePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_load(self) -> float:
        return round(float(self.retries) * self.amount, 2)

    def copy(self) -> MeasurePlan:
        return MeasurePlan(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            retries=self.retries,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_measure_plan(code: str, label: str) -> MeasurePlan:
    """Starts a measure plan in status planned."""
    return MeasurePlan(
        code=code,
        label=label,
        updated_at=0,
        retries=0,
        amount=0.0,
        status=MeasurePlanStatus.PLANNED,
    )


class MeasurePlanRule(Protocol):
    """A rule a measure plan must pass. Check returns its problems, or none."""

    def check(self, item: MeasurePlan) -> list[str]: ...


@dataclass
class MeasurePlanUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MeasurePlan) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class MeasurePlanCodeLengthRule:
    max_length: int

    def check(self, item: MeasurePlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasurePlanAmountRangeRule:
    min: float
    max: float

    def check(self, item: MeasurePlan) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class MeasurePlanLabelLengthRule:
    max_length: int

    def check(self, item: MeasurePlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasurePlanValidator:
    """Runs every rule of a measure plan."""

    rules: list[MeasurePlanRule]

    def validate(self, item: MeasurePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasurePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasurePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_plan_validator() -> MeasurePlanValidator:
    return MeasurePlanValidator(
        rules=[MeasurePlanUpdatedAtRangeRule(min=80, max=86400), MeasurePlanCodeLengthRule(max_length=120), MeasurePlanAmountRangeRule(min=4.8, max=4558.0), MeasurePlanLabelLengthRule(max_length=255)],
    )


def probe_measure_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
