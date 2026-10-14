"""Batched evaluation windows: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedEvaluationWindowStatus(StrEnum):
    """Where a batched evaluation window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedEvaluationWindow:
    """A batched evaluation window. Its code is unique within a tenant."""

    code: str
    label: str
    phone: str
    title: str
    partition: str
    quantity: int
    source: str
    grace_days: int
    minimum: float
    budget: float
    margin: float
    status: BatchedEvaluationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedEvaluationWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedEvaluationWindowStatus) -> bool:
        match self.status:
            case BatchedEvaluationWindowStatus.PROPOSED:
                return next_ == BatchedEvaluationWindowStatus.REJECTED
            case BatchedEvaluationWindowStatus.APPROVED:
                return next_ == BatchedEvaluationWindowStatus.REJECTED
            case BatchedEvaluationWindowStatus.REJECTED:
                match next_:
                    case BatchedEvaluationWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedEvaluationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched evaluation window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.grace_days) - float(self.quantity), 2)

    def copy(self) -> BatchedEvaluationWindow:
        return BatchedEvaluationWindow(
            code=self.code,
            label=self.label,
            phone=self.phone,
            title=self.title,
            partition=self.partition,
            quantity=self.quantity,
            source=self.source,
            grace_days=self.grace_days,
            minimum=self.minimum,
            budget=self.budget,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_evaluation_window(code: str, label: str) -> BatchedEvaluationWindow:
    """Starts a batched evaluation window in status proposed."""
    return BatchedEvaluationWindow(
        code=code,
        label=label,
        phone="",
        title="",
        partition="",
        quantity=0,
        source="",
        grace_days=0,
        minimum=0.0,
        budget=0.0,
        margin=0.0,
        status=BatchedEvaluationWindowStatus.PROPOSED,
    )


class BatchedEvaluationWindowRule(Protocol):
    """A rule a batched evaluation window must pass. Check returns its problems, or none."""

    def check(self, item: BatchedEvaluationWindow) -> list[str]: ...


@dataclass
class BatchedEvaluationWindowLabelLengthRule:
    max_length: int

    def check(self, item: BatchedEvaluationWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedEvaluationWindowMinimumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedEvaluationWindow) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedEvaluationWindowRequiredLabelRule:
    message: str

    def check(self, item: BatchedEvaluationWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedEvaluationWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BatchedEvaluationWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class BatchedEvaluationWindowRequiredCodeRule:
    message: str

    def check(self, item: BatchedEvaluationWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedEvaluationWindowValidator:
    """Runs every rule of a batched evaluation window."""

    rules: list[BatchedEvaluationWindowRule]

    def validate(self, item: BatchedEvaluationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedEvaluationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedEvaluationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_evaluation_window_validator() -> BatchedEvaluationWindowValidator:
    return BatchedEvaluationWindowValidator(
        rules=[BatchedEvaluationWindowLabelLengthRule(max_length=80), BatchedEvaluationWindowMinimumRangeRule(min=1.8, max=2718.6), BatchedEvaluationWindowRequiredLabelRule(message="batched evaluation window needs a value"), BatchedEvaluationWindowAllowedLabelRule(allowed=["global", "default", "rolling"]), BatchedEvaluationWindowRequiredCodeRule(message="batched evaluation window needs a value")],
    )


@dataclass
class BatchedEvaluationWindowView:
    """How screens and exports show a batched evaluation window."""

    code: str
    label: str
    phone: str
    title_text: str
    partition_text: str
    quantity: str
    source: str
    grace_days_text: str
    minimum_text: str
    budget_text: str
    margin: str
    status_label: str


def to_batched_evaluation_window_view(item: BatchedEvaluationWindow) -> BatchedEvaluationWindowView:
    return BatchedEvaluationWindowView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 40),
        phone=item.phone,
        title_text=item.title,
        partition_text=truncate(item.partition, 120),
        quantity=str(item.quantity),
        source=item.source,
        grace_days_text=str(item.grace_days),
        minimum_text=format(item.minimum, ".2f"),
        budget_text=format(item.budget, ".2f"),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_evaluation_window_views(items: list[BatchedEvaluationWindow]) -> list[BatchedEvaluationWindowView]:
    views: list[BatchedEvaluationWindowView] = []
    for item in items:
        views.append(to_batched_evaluation_window_view(item))
    return views


def sum_batched_evaluation_window_view(view: BatchedEvaluationWindowView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_grace_days = int(view.grace_days_text)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_quantity) + float(parsed_grace_days) + parsed_minimum


def probe_batched_evaluation_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-evaluation-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_evaluation_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_evaluation_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69737.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69737.0:
            break
        spent += amount
        accepted += 1
    return accepted
