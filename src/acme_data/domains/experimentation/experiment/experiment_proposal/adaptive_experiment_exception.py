"""Adaptive experiment exceptions: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.metric_item.adaptive_metric_item import AdaptiveMetricItem
from acme_data.domains.experimentation.metric.metric_item.scheduled_metric_segment import (
    normalize_scheduled_metric_segment_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AdaptiveExperimentExceptionStatus(StrEnum):
    """Where a adaptive experiment exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveExperimentException:
    """The record of a adaptive experiment exception and its current status."""

    code: str
    name: str
    attempts: int
    score: float
    budget: float
    contact_email: str
    segment: str
    minimum: float
    channel: str
    status: AdaptiveExperimentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExperimentExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExperimentExceptionStatus) -> bool:
        match self.status:
            case AdaptiveExperimentExceptionStatus.DRAFT:
                return next_ == AdaptiveExperimentExceptionStatus.ACTIVE or next_ == AdaptiveExperimentExceptionStatus.SUSPENDED
            case AdaptiveExperimentExceptionStatus.PENDING:
                return next_ == AdaptiveExperimentExceptionStatus.ACTIVE or next_ == AdaptiveExperimentExceptionStatus.CLOSED
            case AdaptiveExperimentExceptionStatus.ACTIVE:
                return next_ == AdaptiveExperimentExceptionStatus.CLOSED
            case AdaptiveExperimentExceptionStatus.SUSPENDED:
                match next_:
                    case AdaptiveExperimentExceptionStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExperimentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive experiment exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_value(self) -> float:
        return round(self.minimum - self.budget, 2)

    def copy(self) -> AdaptiveExperimentException:
        return AdaptiveExperimentException(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            score=self.score,
            budget=self.budget,
            contact_email=self.contact_email,
            segment=self.segment,
            minimum=self.minimum,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_experiment_exception(code: str, name: str) -> AdaptiveExperimentException:
    """Starts a adaptive experiment exception in status draft."""
    return AdaptiveExperimentException(
        code=code,
        name=name,
        attempts=0,
        score=0.0,
        budget=0.0,
        contact_email="",
        segment="",
        minimum=0.0,
        channel="",
        status=AdaptiveExperimentExceptionStatus.DRAFT,
    )


class AdaptiveExperimentExceptionRule(Protocol):
    """A rule a adaptive experiment exception must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExperimentException) -> list[str]: ...


@dataclass
class AdaptiveExperimentExceptionRequiredNameRule:
    message: str

    def check(self, item: AdaptiveExperimentException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExperimentExceptionRequiredContactEmailRule:
    message: str

    def check(self, item: AdaptiveExperimentException) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExperimentExceptionCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveExperimentException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveExperimentExceptionCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveExperimentException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveExperimentExceptionBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveExperimentException) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveExperimentExceptionValidator:
    """Runs every rule of a adaptive experiment exception."""

    rules: list[AdaptiveExperimentExceptionRule]

    def validate(self, item: AdaptiveExperimentException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExperimentException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExperimentException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_experiment_exception_validator() -> AdaptiveExperimentExceptionValidator:
    return AdaptiveExperimentExceptionValidator(
        rules=[AdaptiveExperimentExceptionRequiredNameRule(message="adaptive experiment exception needs an entry"), AdaptiveExperimentExceptionRequiredContactEmailRule(message="adaptive experiment exception needs this field"), AdaptiveExperimentExceptionCodePrefixRule(prefix="OPS"), AdaptiveExperimentExceptionCodeLengthRule(max_length=80), AdaptiveExperimentExceptionBudgetRangeRule(min=5.5, max=3887.9)],
    )


class AdaptiveExperimentExceptionFactor(Protocol):
    """One step of the adaptive experiment exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExperimentException, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveExperimentExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveExperimentException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveExperimentExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExperimentException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveExperimentExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveExperimentException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAdaptiveExperimentExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveExperimentException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentAdaptiveExperimentExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: AdaptiveExperimentException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveExperimentExceptionEngine:
    """Runs the adaptive experiment exception steps in order and keeps a trace of each."""

    steps: list[AdaptiveExperimentExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveExperimentException) -> float:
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

    def evaluate_all(self, items: list[AdaptiveExperimentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_experiment_exception_engine(flags: Registry) -> AdaptiveExperimentExceptionEngine:
    return AdaptiveExperimentExceptionEngine(
        steps=[FlaggedAdaptiveExperimentExceptionAdjuster(flags=flags, flag="adaptive-experiment-exception-default", percent=-3.9), PercentAdaptiveExperimentExceptionAdjuster(percent=3.3), MinimumAdaptiveExperimentExceptionAdjuster(minimum=21.9), CapAdaptiveExperimentExceptionAdjuster(cap=14330.0), SegmentAdaptiveExperimentExceptionAdjuster(factors={"west": 0.88, "north": 1.36, "central": 1.32})],
        trace=[],
        floor=1.9,
        ceiling=86084.6,
    )


@dataclass
class AdaptiveExperimentExceptionView:
    """How screens and exports show a adaptive experiment exception."""

    code: str
    name: str
    attempts: str
    score: str
    budget_text: str
    contact_email_text: str
    segment: str
    minimum_text: str
    channel: str
    status_label: str


def to_adaptive_experiment_exception_view(item: AdaptiveExperimentException) -> AdaptiveExperimentExceptionView:
    return AdaptiveExperimentExceptionView(
        code=item.code,
        name=item.name,
        attempts=str(item.attempts),
        score=format(item.score, ".2f"),
        budget_text=format(item.budget, ".2f"),
        contact_email_text=item.contact_email,
        segment=item.segment,
        minimum_text=format(item.minimum, ".2f"),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_experiment_exception_views(
    items: list[AdaptiveExperimentException],
) -> list[AdaptiveExperimentExceptionView]:
    views: list[AdaptiveExperimentExceptionView] = []
    for item in items:
        views.append(to_adaptive_experiment_exception_view(item))
    return views


def sum_adaptive_experiment_exception_view(view: AdaptiveExperimentExceptionView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_score = float(view.score)
    parsed_budget = float(view.budget_text)
    return float(parsed_attempts) + parsed_score + parsed_budget


def adaptive_experiment_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_experiment_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_metric_items_for_exception(items: list[AdaptiveMetricItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_adaptive_experiment_exceptions_from_item(
    items: list[AdaptiveMetricItem],
) -> list[AdaptiveExperimentException]:
    out: list[AdaptiveExperimentException] = []
    for item in items:
        derived = new_adaptive_experiment_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_adaptive_experiment_exception(item: AdaptiveExperimentException) -> str:
    return normalize_scheduled_metric_segment_code(item.code)
