"""Scheduled mapping exceptions: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledMappingExceptionStatus(StrEnum):
    """Where a scheduled mapping exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledMappingException:
    """One scheduled mapping exception, with what the planners need to act on it."""

    code: str
    name: str
    archived: bool
    floor_value: float
    contact_email: str
    starts_at: int
    status: ScheduledMappingExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingExceptionStatus) -> bool:
        match self.status:
            case ScheduledMappingExceptionStatus.PLANNED:
                return next_ == ScheduledMappingExceptionStatus.SCHEDULED or next_ == ScheduledMappingExceptionStatus.COMPLETED
            case ScheduledMappingExceptionStatus.SCHEDULED:
                match next_:
                    case ScheduledMappingExceptionStatus.IN_PROGRESS | ScheduledMappingExceptionStatus.CANCELLED:
                        return True
                return False
            case ScheduledMappingExceptionStatus.IN_PROGRESS:
                match next_:
                    case ScheduledMappingExceptionStatus.COMPLETED | ScheduledMappingExceptionStatus.CANCELLED:
                        return True
                return False
            case ScheduledMappingExceptionStatus.COMPLETED:
                return next_ == ScheduledMappingExceptionStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledMappingExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled mapping exception'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.starts_at) - self.floor_value, 2)

    def copy(self) -> ScheduledMappingException:
        return ScheduledMappingException(
            code=self.code,
            name=self.name,
            archived=self.archived,
            floor_value=self.floor_value,
            contact_email=self.contact_email,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_mapping_exception(code: str, name: str) -> ScheduledMappingException:
    """Starts a scheduled mapping exception in status planned."""
    return ScheduledMappingException(
        code=code,
        name=name,
        archived=False,
        floor_value=0.0,
        contact_email="",
        starts_at=0,
        status=ScheduledMappingExceptionStatus.PLANNED,
    )


class ScheduledMappingExceptionRule(Protocol):
    """A rule a scheduled mapping exception must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMappingException) -> list[str]: ...


@dataclass
class ScheduledMappingExceptionRequiredNameRule:
    message: str

    def check(self, item: ScheduledMappingException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingExceptionRequiredCodeRule:
    message: str

    def check(self, item: ScheduledMappingException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingExceptionAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledMappingException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class ScheduledMappingExceptionNameLengthRule:
    max_length: int

    def check(self, item: ScheduledMappingException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMappingExceptionRequiredContactEmailRule:
    message: str

    def check(self, item: ScheduledMappingException) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingExceptionCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledMappingException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMappingExceptionValidator:
    """Runs every rule of a scheduled mapping exception."""

    rules: list[ScheduledMappingExceptionRule]

    def validate(self, item: ScheduledMappingException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMappingException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMappingException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_mapping_exception_validator() -> ScheduledMappingExceptionValidator:
    return ScheduledMappingExceptionValidator(
        rules=[ScheduledMappingExceptionRequiredNameRule(message="scheduled mapping exception needs this field"), ScheduledMappingExceptionRequiredCodeRule(message="scheduled mapping exception needs an entry"), ScheduledMappingExceptionAllowedNameRule(allowed=["manual"]), ScheduledMappingExceptionNameLengthRule(max_length=64), ScheduledMappingExceptionRequiredContactEmailRule(message="scheduled mapping exception needs this field"), ScheduledMappingExceptionCodeLengthRule(max_length=1000)],
    )


class ScheduledMappingExceptionModifier(Protocol):
    """One step of the scheduled mapping exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMappingException, value: float) -> float: ...


@dataclass
class PercentScheduledMappingExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMappingException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledMappingExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledMappingException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledMappingExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMappingException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledMappingExceptionEngine:
    """Runs the scheduled mapping exception steps in order and keeps a trace of each."""

    steps: list[ScheduledMappingExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledMappingException) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMappingException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_mapping_exception_engine() -> ScheduledMappingExceptionEngine:
    return ScheduledMappingExceptionEngine(
        steps=[PercentScheduledMappingExceptionAdjuster(percent=15.4), TieredScheduledMappingExceptionAdjuster(bounds=[1075.0, 4478.0, 9014.0, 9595.0], rates=[1.19, 0.97, 1.11, 0.97]), RoundingScheduledMappingExceptionAdjuster(step=0.05)],
        trace=[],
        floor=2.1,
        ceiling=13130.1,
    )


def classify_scheduled_mapping_exception(score: float) -> str:
    """Names the band a scheduled mapping exception score falls in."""
    if score < 9.0:
        return "high"
    if score < 73.1:
        return "minimal"
    return "ok"


def scheduled_mapping_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def scheduled_mapping_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
