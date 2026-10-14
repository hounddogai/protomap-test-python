"""Batched metric plans: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedMetricPlanStatus(StrEnum):
    """Where a batched metric plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedMetricPlan:
    """A batched metric plan as the metric team keeps it."""

    code: str
    label: str
    model_id: str
    archived: bool
    amount: float
    minimum: float
    status: BatchedMetricPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMetricPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedMetricPlanStatus) -> bool:
        match self.status:
            case BatchedMetricPlanStatus.PLANNED:
                return next_ == BatchedMetricPlanStatus.CANCELLED
            case BatchedMetricPlanStatus.SCHEDULED:
                return next_ == BatchedMetricPlanStatus.IN_PROGRESS or next_ == BatchedMetricPlanStatus.COMPLETED
            case BatchedMetricPlanStatus.IN_PROGRESS:
                match next_:
                    case BatchedMetricPlanStatus.CANCELLED:
                        return True
                return False
            case BatchedMetricPlanStatus.COMPLETED:
                return next_ == BatchedMetricPlanStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedMetricPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched metric plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_total(self) -> float:
        return round(self.minimum + self.amount, 2)

    def copy(self) -> BatchedMetricPlan:
        return BatchedMetricPlan(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            archived=self.archived,
            amount=self.amount,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_metric_plan(code: str, label: str) -> BatchedMetricPlan:
    """Starts a batched metric plan in status planned."""
    return BatchedMetricPlan(
        code=code,
        label=label,
        model_id="",
        archived=False,
        amount=0.0,
        minimum=0.0,
        status=BatchedMetricPlanStatus.PLANNED,
    )


class BatchedMetricPlanRule(Protocol):
    """A rule a batched metric plan must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMetricPlan) -> list[str]: ...


@dataclass
class BatchedMetricPlanLabelLengthRule:
    max_length: int

    def check(self, item: BatchedMetricPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMetricPlanRequiredLabelRule:
    message: str

    def check(self, item: BatchedMetricPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMetricPlanModelIdLengthRule:
    max_length: int

    def check(self, item: BatchedMetricPlan) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMetricPlanMinimumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedMetricPlan) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedMetricPlanArchivedGuardRule:
    limit: float

    def check(self, item: BatchedMetricPlan) -> list[str]:
        if item.archived and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while archived"]
        return []


@dataclass
class BatchedMetricPlanAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedMetricPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class BatchedMetricPlanValidator:
    """Runs every rule of a batched metric plan."""

    rules: list[BatchedMetricPlanRule]

    def validate(self, item: BatchedMetricPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedMetricPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMetricPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_metric_plan_validator() -> BatchedMetricPlanValidator:
    return BatchedMetricPlanValidator(
        rules=[BatchedMetricPlanLabelLengthRule(max_length=64), BatchedMetricPlanRequiredLabelRule(message="batched metric plan needs this field"), BatchedMetricPlanModelIdLengthRule(max_length=120), BatchedMetricPlanMinimumRangeRule(min=5.0, max=4245.2), BatchedMetricPlanArchivedGuardRule(limit=1.8), BatchedMetricPlanAllowedLabelRule(allowed=[])],
    )


class BatchedMetricPlanAdjuster(Protocol):
    """One step of the batched metric plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedMetricPlan, value: float) -> float: ...


@dataclass
class MinimumBatchedMetricPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedMetricPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBatchedMetricPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedMetricPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedMetricPlanAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: BatchedMetricPlan, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class PercentBatchedMetricPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedMetricPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedMetricPlanEngine:
    """Runs the batched metric plan steps in order and keeps a trace of each."""

    steps: list[BatchedMetricPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedMetricPlan) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[BatchedMetricPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_metric_plan_engine(flags: Registry) -> BatchedMetricPlanEngine:
    return BatchedMetricPlanEngine(
        steps=[MinimumBatchedMetricPlanAdjuster(minimum=31.5), FlaggedBatchedMetricPlanAdjuster(flags=flags, flag="batched-metric-plan-regional", percent=-8.4), BatchedMetricPlanAmountOffsetAdjuster(weight=0.49), PercentBatchedMetricPlanAdjuster(percent=-6.7)],
        trace=[],
        floor=3.8,
        ceiling=19644.4,
    )


def batched_metric_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82233.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82233.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_metric_plan(score: float) -> str:
    """Names the band a batched metric plan score falls in."""
    if score < 58.6:
        return "ok"
    if score < 63.9:
        return "watch"
    if score < 81.6:
        return "medium"
    if score < 93.1:
        return "minimal"
    return "high"


def merge_batched_metric_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_metric_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
