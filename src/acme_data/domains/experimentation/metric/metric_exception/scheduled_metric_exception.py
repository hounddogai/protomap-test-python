"""Scheduled metric exceptions: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ScheduledMetricExceptionStatus(StrEnum):
    """Where a scheduled metric exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledMetricException:
    """A scheduled metric exception. Its code is unique within a tenant."""

    code: str
    title: str
    margin: float
    rate: float
    floor_value: float
    timezone: str
    attempts: int
    capacity: int
    ceiling: float
    status: ScheduledMetricExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMetricExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMetricExceptionStatus) -> bool:
        match self.status:
            case ScheduledMetricExceptionStatus.DRAFT:
                match next_:
                    case ScheduledMetricExceptionStatus.CLOSED:
                        return True
                return False
            case ScheduledMetricExceptionStatus.PENDING:
                match next_:
                    case ScheduledMetricExceptionStatus.SUSPENDED | ScheduledMetricExceptionStatus.CLOSED:
                        return True
                return False
            case ScheduledMetricExceptionStatus.ACTIVE:
                return next_ == ScheduledMetricExceptionStatus.SUSPENDED
            case ScheduledMetricExceptionStatus.SUSPENDED:
                return next_ == ScheduledMetricExceptionStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledMetricExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled metric exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled metric exception'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.rate + float(self.attempts), 2)

    def copy(self) -> ScheduledMetricException:
        return ScheduledMetricException(
            code=self.code,
            title=self.title,
            margin=self.margin,
            rate=self.rate,
            floor_value=self.floor_value,
            timezone=self.timezone,
            attempts=self.attempts,
            capacity=self.capacity,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_metric_exception(code: str, title: str) -> ScheduledMetricException:
    """Starts a scheduled metric exception in status draft."""
    return ScheduledMetricException(
        code=code,
        title=title,
        margin=0.0,
        rate=0.0,
        floor_value=0.0,
        timezone="",
        attempts=0,
        capacity=0,
        ceiling=0.0,
        status=ScheduledMetricExceptionStatus.DRAFT,
    )


class ScheduledMetricExceptionRule(Protocol):
    """A rule a scheduled metric exception must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMetricException) -> list[str]: ...


@dataclass
class ScheduledMetricExceptionRequiredTimezoneRule:
    message: str

    def check(self, item: ScheduledMetricException) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMetricExceptionTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledMetricException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMetricExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledMetricException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledMetricExceptionValidator:
    """Runs every rule of a scheduled metric exception."""

    rules: list[ScheduledMetricExceptionRule]

    def validate(self, item: ScheduledMetricException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMetricException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMetricException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_metric_exception_validator() -> ScheduledMetricExceptionValidator:
    return ScheduledMetricExceptionValidator(
        rules=[ScheduledMetricExceptionRequiredTimezoneRule(message="scheduled metric exception needs this field"), ScheduledMetricExceptionTitleLengthRule(max_length=255), ScheduledMetricExceptionCodePrefixRule(prefix="OPS")],
    )


class ScheduledMetricExceptionFactor(Protocol):
    """One step of the scheduled metric exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMetricException, value: float) -> float: ...


@dataclass
class PercentScheduledMetricExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMetricException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleScheduledMetricExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledMetricException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapScheduledMetricExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledMetricException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledMetricExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledMetricException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledMetricExceptionEngine:
    """Runs the scheduled metric exception steps in order and keeps a trace of each."""

    steps: list[ScheduledMetricExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledMetricException) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[ScheduledMetricException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_metric_exception_engine(flags: Registry) -> ScheduledMetricExceptionEngine:
    return ScheduledMetricExceptionEngine(
        steps=[PercentScheduledMetricExceptionAdjuster(percent=15.0), TitleScheduledMetricExceptionAdjuster(factors={"north": 1.11}), CapScheduledMetricExceptionAdjuster(cap=588.0), FlaggedScheduledMetricExceptionAdjuster(flags=flags, flag="scheduled-metric-exception-scheduled", percent=-4.4)],
        trace=[],
        floor=0.4,
        ceiling=81303.3,
    )


@dataclass
class ScheduledMetricExceptionView:
    """How screens and exports show a scheduled metric exception."""

    code_text: str
    title: str
    margin_text: str
    rate: str
    floor_value: str
    timezone: str
    attempts: str
    capacity: str
    ceiling: str
    status_label: str


def to_scheduled_metric_exception_view(item: ScheduledMetricException) -> ScheduledMetricExceptionView:
    return ScheduledMetricExceptionView(
        code_text=item.code,
        title=truncate(item.title, 80),
        margin_text=format(item.margin, ".2f"),
        rate=format(item.rate, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        timezone=item.timezone,
        attempts=str(item.attempts),
        capacity=str(item.capacity),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_metric_exception_views(
    items: list[ScheduledMetricException],
) -> list[ScheduledMetricExceptionView]:
    views: list[ScheduledMetricExceptionView] = []
    for item in items:
        views.append(to_scheduled_metric_exception_view(item))
    return views


def sum_scheduled_metric_exception_view(view: ScheduledMetricExceptionView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_rate = float(view.rate)
    parsed_floor_value = float(view.floor_value)
    return parsed_margin + parsed_rate + parsed_floor_value


def scheduled_metric_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_metric_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20574.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20574.0:
            break
        spent += amount
        accepted += 1
    return accepted
