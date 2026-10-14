"""Adaptive consumer lag windows: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveConsumerLagWindowStatus(StrEnum):
    """Where a adaptive consumer lag window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveConsumerLagWindow:
    """One adaptive consumer lag window, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    attempts: int
    created_at: int
    feature_name: str
    sample_rate: float
    duration_minutes: int
    status: AdaptiveConsumerLagWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConsumerLagWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConsumerLagWindowStatus) -> bool:
        match self.status:
            case AdaptiveConsumerLagWindowStatus.PLANNED:
                return next_ == AdaptiveConsumerLagWindowStatus.IN_PROGRESS
            case AdaptiveConsumerLagWindowStatus.SCHEDULED:
                return next_ == AdaptiveConsumerLagWindowStatus.COMPLETED
            case AdaptiveConsumerLagWindowStatus.IN_PROGRESS:
                return next_ == AdaptiveConsumerLagWindowStatus.COMPLETED or next_ == AdaptiveConsumerLagWindowStatus.CANCELLED
            case AdaptiveConsumerLagWindowStatus.COMPLETED:
                match next_:
                    case AdaptiveConsumerLagWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveConsumerLagWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive consumer lag window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.attempts) - self.sample_rate, 2)

    def copy(self) -> AdaptiveConsumerLagWindow:
        return AdaptiveConsumerLagWindow(
            code=self.code,
            name=self.name,
            version=self.version,
            attempts=self.attempts,
            created_at=self.created_at,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_consumer_lag_window(code: str, name: str) -> AdaptiveConsumerLagWindow:
    """Starts a adaptive consumer lag window in status planned."""
    return AdaptiveConsumerLagWindow(
        code=code,
        name=name,
        version=0,
        attempts=0,
        created_at=0,
        feature_name="",
        sample_rate=0.0,
        duration_minutes=0,
        status=AdaptiveConsumerLagWindowStatus.PLANNED,
    )


class AdaptiveConsumerLagWindowRule(Protocol):
    """A rule a adaptive consumer lag window must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConsumerLagWindow) -> list[str]: ...


@dataclass
class AdaptiveConsumerLagWindowRequiredNameRule:
    message: str

    def check(self, item: AdaptiveConsumerLagWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConsumerLagWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: AdaptiveConsumerLagWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class AdaptiveConsumerLagWindowSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveConsumerLagWindow) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveConsumerLagWindowValidator:
    """Runs every rule of a adaptive consumer lag window."""

    rules: list[AdaptiveConsumerLagWindowRule]

    def validate(self, item: AdaptiveConsumerLagWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveConsumerLagWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConsumerLagWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_consumer_lag_window_validator() -> AdaptiveConsumerLagWindowValidator:
    return AdaptiveConsumerLagWindowValidator(
        rules=[AdaptiveConsumerLagWindowRequiredNameRule(message="adaptive consumer lag window needs an entry"), AdaptiveConsumerLagWindowAllowedNameRule(allowed=[]), AdaptiveConsumerLagWindowSampleRateRangeRule(min=1.6, max=1042.4)],
    )


class AdaptiveConsumerLagWindowModifier(Protocol):
    """One step of the adaptive consumer lag window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConsumerLagWindow, value: float) -> float: ...


@dataclass
class AdaptiveConsumerLagWindowDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: AdaptiveConsumerLagWindow, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapAdaptiveConsumerLagWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveConsumerLagWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumAdaptiveConsumerLagWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveConsumerLagWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveConsumerLagWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveConsumerLagWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveConsumerLagWindowEngine:
    """Runs the adaptive consumer lag window steps in order and keeps a trace of each."""

    steps: list[AdaptiveConsumerLagWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveConsumerLagWindow) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveConsumerLagWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_consumer_lag_window_engine() -> AdaptiveConsumerLagWindowEngine:
    return AdaptiveConsumerLagWindowEngine(
        steps=[AdaptiveConsumerLagWindowDurationMinutesOffsetAdjuster(weight=0.99), CapAdaptiveConsumerLagWindowAdjuster(cap=35998.0), MinimumAdaptiveConsumerLagWindowAdjuster(minimum=37.1), RoundingAdaptiveConsumerLagWindowAdjuster(step=0.5)],
        trace=[],
        floor=0.0,
        ceiling=45845.1,
    )


@dataclass
class AdaptiveConsumerLagWindowView:
    """How screens and exports show a adaptive consumer lag window."""

    code: str
    name_text: str
    version_text: str
    attempts: str
    created_at: str
    feature_name: str
    sample_rate_text: str
    duration_minutes: str
    status_label: str


def to_adaptive_consumer_lag_window_view(item: AdaptiveConsumerLagWindow) -> AdaptiveConsumerLagWindowView:
    return AdaptiveConsumerLagWindowView(
        code=truncate(item.code, 40),
        name_text=item.name,
        version_text=str(item.version),
        attempts=str(item.attempts),
        created_at=str(item.created_at),
        feature_name=item.feature_name,
        sample_rate_text=format(item.sample_rate, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_consumer_lag_window_views(
    items: list[AdaptiveConsumerLagWindow],
) -> list[AdaptiveConsumerLagWindowView]:
    views: list[AdaptiveConsumerLagWindowView] = []
    for item in items:
        views.append(to_adaptive_consumer_lag_window_view(item))
    return views


def sum_adaptive_consumer_lag_window_view(view: AdaptiveConsumerLagWindowView) -> float:
    parsed_version = int(view.version_text)
    parsed_attempts = int(view.attempts)
    parsed_created_at = int(view.created_at)
    return float(parsed_version) + float(parsed_attempts) + float(parsed_created_at)


def adaptive_consumer_lag_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_consumer_lag_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93163.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93163.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_consumer_lag_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
