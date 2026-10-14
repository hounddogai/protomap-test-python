"""Regional query plan exceptions: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalQueryPlanExceptionStatus(StrEnum):
    """Where a regional query plan exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalQueryPlanException:
    """A regional query plan exception. Its code is unique within a tenant."""

    code: str
    label: str
    priority: int
    null_ratio: float
    budget: float
    sample_rate: float
    version: int
    limit: int
    ceiling: float
    accuracy: float
    starts_at: int
    status: RegionalQueryPlanExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQueryPlanExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalQueryPlanExceptionStatus) -> bool:
        match self.status:
            case RegionalQueryPlanExceptionStatus.NEW:
                match next_:
                    case RegionalQueryPlanExceptionStatus.RUNNING:
                        return True
                return False
            case RegionalQueryPlanExceptionStatus.QUEUED:
                match next_:
                    case RegionalQueryPlanExceptionStatus.DONE | RegionalQueryPlanExceptionStatus.FAILED:
                        return True
                return False
            case RegionalQueryPlanExceptionStatus.RUNNING:
                match next_:
                    case RegionalQueryPlanExceptionStatus.FAILED:
                        return True
                return False
            case RegionalQueryPlanExceptionStatus.DONE:
                return next_ == RegionalQueryPlanExceptionStatus.FAILED
        return False

    def move_to(self, next_: RegionalQueryPlanExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional query plan exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(float(self.priority) * self.ceiling, 2)

    def copy(self) -> RegionalQueryPlanException:
        return RegionalQueryPlanException(
            code=self.code,
            label=self.label,
            priority=self.priority,
            null_ratio=self.null_ratio,
            budget=self.budget,
            sample_rate=self.sample_rate,
            version=self.version,
            limit=self.limit,
            ceiling=self.ceiling,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_query_plan_exception(code: str, label: str) -> RegionalQueryPlanException:
    """Starts a regional query plan exception in status new."""
    return RegionalQueryPlanException(
        code=code,
        label=label,
        priority=0,
        null_ratio=0.0,
        budget=0.0,
        sample_rate=0.0,
        version=0,
        limit=0,
        ceiling=0.0,
        accuracy=0.0,
        starts_at=0,
        status=RegionalQueryPlanExceptionStatus.NEW,
    )


class RegionalQueryPlanExceptionRule(Protocol):
    """A rule a regional query plan exception must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQueryPlanException) -> list[str]: ...


@dataclass
class RegionalQueryPlanExceptionLabelLengthRule:
    max_length: int

    def check(self, item: RegionalQueryPlanException) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQueryPlanExceptionNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalQueryPlanException) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalQueryPlanExceptionBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalQueryPlanException) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class RegionalQueryPlanExceptionRequiredLabelRule:
    message: str

    def check(self, item: RegionalQueryPlanException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQueryPlanExceptionSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalQueryPlanException) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class RegionalQueryPlanExceptionValidator:
    """Runs every rule of a regional query plan exception."""

    rules: list[RegionalQueryPlanExceptionRule]

    def validate(self, item: RegionalQueryPlanException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalQueryPlanException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQueryPlanException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_query_plan_exception_validator() -> RegionalQueryPlanExceptionValidator:
    return RegionalQueryPlanExceptionValidator(
        rules=[RegionalQueryPlanExceptionLabelLengthRule(max_length=16), RegionalQueryPlanExceptionNullRatioRangeRule(min=2.1, max=924.3), RegionalQueryPlanExceptionBudgetRangeRule(min=2.9, max=1698.6), RegionalQueryPlanExceptionRequiredLabelRule(message="regional query plan exception needs a value"), RegionalQueryPlanExceptionSampleRateRangeRule(min=7.8, max=2272.9)],
    )


@dataclass
class RegionalQueryPlanExceptionView:
    """How screens and exports show a regional query plan exception."""

    code: str
    label: str
    priority: str
    null_ratio: str
    budget: str
    sample_rate_text: str
    version: str
    limit: str
    ceiling: str
    accuracy: str
    starts_at: str
    status_label: str


def to_regional_query_plan_exception_view(item: RegionalQueryPlanException) -> RegionalQueryPlanExceptionView:
    return RegionalQueryPlanExceptionView(
        code=item.code,
        label=item.label,
        priority=str(item.priority),
        null_ratio=format(item.null_ratio, ".2f"),
        budget=format(item.budget, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        version=str(item.version),
        limit=str(item.limit),
        ceiling=format(item.ceiling, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_query_plan_exception_views(
    items: list[RegionalQueryPlanException],
) -> list[RegionalQueryPlanExceptionView]:
    views: list[RegionalQueryPlanExceptionView] = []
    for item in items:
        views.append(to_regional_query_plan_exception_view(item))
    return views


def sum_regional_query_plan_exception_view(view: RegionalQueryPlanExceptionView) -> float:
    parsed_priority = int(view.priority)
    parsed_null_ratio = float(view.null_ratio)
    parsed_budget = float(view.budget)
    return float(parsed_priority) + parsed_null_ratio + parsed_budget


def regional_query_plan_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88371.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88371.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_regional_query_plan_exception(score: float) -> str:
    """Names the band a regional query plan exception score falls in."""
    if score < 2.0:
        return "medium"
    if score < 7.1:
        return "watch"
    if score < 51.8:
        return "low"
    if score < 79.3:
        return "ok"
    return "elevated"


def probe_regional_query_plan_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-query-plan-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_query_plan_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
