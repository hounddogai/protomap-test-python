"""Adaptive training run budgets: the record, its validation rules, calculation, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_batch.rollback_summary import (
    RollbackSummary,
    rollback_summary_bucket,
)
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class AdaptiveTrainingRunBudgetStatus(StrEnum):
    """Where a adaptive training run budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveTrainingRunBudget:
    """A adaptive training run budget. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    channel: str
    rate: float
    capacity: int
    phone: str
    status: AdaptiveTrainingRunBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveTrainingRunBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveTrainingRunBudgetStatus) -> bool:
        match self.status:
            case AdaptiveTrainingRunBudgetStatus.DRAFT:
                return next_ == AdaptiveTrainingRunBudgetStatus.PENDING or next_ == AdaptiveTrainingRunBudgetStatus.ACTIVE
            case AdaptiveTrainingRunBudgetStatus.PENDING:
                match next_:
                    case AdaptiveTrainingRunBudgetStatus.CLOSED:
                        return True
                return False
            case AdaptiveTrainingRunBudgetStatus.ACTIVE:
                match next_:
                    case AdaptiveTrainingRunBudgetStatus.CLOSED:
                        return True
                return False
            case AdaptiveTrainingRunBudgetStatus.SUSPENDED:
                match next_:
                    case AdaptiveTrainingRunBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveTrainingRunBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive training run budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(float(self.capacity) * self.rate, 2)

    def copy(self) -> AdaptiveTrainingRunBudget:
        return AdaptiveTrainingRunBudget(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            channel=self.channel,
            rate=self.rate,
            capacity=self.capacity,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_adaptive_training_run_budget(code: str, title: str) -> AdaptiveTrainingRunBudget:
    """Starts a adaptive training run budget in status draft."""
    return AdaptiveTrainingRunBudget(
        code=code,
        title=title,
        attempts=0,
        channel="",
        rate=0.0,
        capacity=0,
        phone="",
        status=AdaptiveTrainingRunBudgetStatus.DRAFT,
    )


class AdaptiveTrainingRunBudgetRule(Protocol):
    """A rule a adaptive training run budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveTrainingRunBudget) -> list[str]: ...


@dataclass
class AdaptiveTrainingRunBudgetRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveTrainingRunBudget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTrainingRunBudgetRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveTrainingRunBudget) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveTrainingRunBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveTrainingRunBudget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveTrainingRunBudgetChannelLengthRule:
    max_length: int

    def check(self, item: AdaptiveTrainingRunBudget) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveTrainingRunBudgetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveTrainingRunBudget) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveTrainingRunBudgetValidator:
    """Runs every rule of a adaptive training run budget."""

    rules: list[AdaptiveTrainingRunBudgetRule]

    def validate(self, item: AdaptiveTrainingRunBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveTrainingRunBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveTrainingRunBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_training_run_budget_validator() -> AdaptiveTrainingRunBudgetValidator:
    return AdaptiveTrainingRunBudgetValidator(
        rules=[AdaptiveTrainingRunBudgetRequiredTitleRule(message="adaptive training run budget needs this field"), AdaptiveTrainingRunBudgetRateRangeRule(min=7.3, max=1784.4), AdaptiveTrainingRunBudgetCapacityRangeRule(min=64, max=64), AdaptiveTrainingRunBudgetChannelLengthRule(max_length=16), AdaptiveTrainingRunBudgetAttemptsRangeRule(min=80, max=120)],
    )


class AdaptiveTrainingRunBudgetModifier(Protocol):
    """One step of the adaptive training run budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveTrainingRunBudget, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveTrainingRunBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveTrainingRunBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveTrainingRunBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveTrainingRunBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelAdaptiveTrainingRunBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AdaptiveTrainingRunBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveTrainingRunBudgetEngine:
    """Runs the adaptive training run budget steps in order and keeps a trace of each."""

    steps: list[AdaptiveTrainingRunBudgetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveTrainingRunBudget) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[AdaptiveTrainingRunBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_training_run_budget_engine(flags: Registry) -> AdaptiveTrainingRunBudgetEngine:
    return AdaptiveTrainingRunBudgetEngine(
        steps=[FlaggedAdaptiveTrainingRunBudgetAdjuster(flags=flags, flag="adaptive-training-run-budget-weighted", percent=-0.2), PercentAdaptiveTrainingRunBudgetAdjuster(percent=-18.1), ChannelAdaptiveTrainingRunBudgetAdjuster(factors={"east": 0.92, "west": 1.05})],
        trace=[],
        floor=0.1,
        ceiling=75112.1,
    )


def adaptive_training_run_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70732.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70732.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_training_run_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_rollback_summaries_for_budget(items: list[RollbackSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_adaptive_training_run_budgets_from_summary(
    items: list[RollbackSummary],
) -> list[AdaptiveTrainingRunBudget]:
    out: list[AdaptiveTrainingRunBudget] = []
    for item in items:
        derived = new_adaptive_training_run_budget(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_adaptive_training_run_budget(item: AdaptiveTrainingRunBudget) -> str:
    return rollback_summary_bucket(item.projected_value())
