"""Experiment windows: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ExperimentWindowStatus(StrEnum):
    """Where a experiment window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentWindow:
    """A experiment window as the experiment team keeps it."""

    code: str
    label: str
    watermark: int
    window_days: int
    summary: str
    status: ExperimentWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentWindowStatus) -> bool:
        match self.status:
            case ExperimentWindowStatus.PLANNED:
                return next_ == ExperimentWindowStatus.IN_PROGRESS or next_ == ExperimentWindowStatus.COMPLETED
            case ExperimentWindowStatus.SCHEDULED:
                return next_ == ExperimentWindowStatus.IN_PROGRESS
            case ExperimentWindowStatus.IN_PROGRESS:
                return next_ == ExperimentWindowStatus.COMPLETED or next_ == ExperimentWindowStatus.CANCELLED
            case ExperimentWindowStatus.COMPLETED:
                match next_:
                    case ExperimentWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'experiment window'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.watermark) + float(self.window_days), 2)

    def copy(self) -> ExperimentWindow:
        return ExperimentWindow(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            window_days=self.window_days,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_experiment_window(code: str, label: str) -> ExperimentWindow:
    """Starts a experiment window in status planned."""
    return ExperimentWindow(
        code=code,
        label=label,
        watermark=0,
        window_days=0,
        summary="",
        status=ExperimentWindowStatus.PLANNED,
    )


class ExperimentWindowRule(Protocol):
    """A rule a experiment window must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentWindow) -> list[str]: ...


@dataclass
class ExperimentWindowWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentWindow) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ExperimentWindowRequiredSummaryRule:
    message: str

    def check(self, item: ExperimentWindow) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentWindowSummaryLengthRule:
    max_length: int

    def check(self, item: ExperimentWindow) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentWindowValidator:
    """Runs every rule of a experiment window."""

    rules: list[ExperimentWindowRule]

    def validate(self, item: ExperimentWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_window_validator() -> ExperimentWindowValidator:
    return ExperimentWindowValidator(
        rules=[ExperimentWindowWatermarkRangeRule(min=16, max=32), ExperimentWindowRequiredSummaryRule(message="experiment window needs this field"), ExperimentWindowSummaryLengthRule(max_length=80)],
    )


class ExperimentWindowAdjuster(Protocol):
    """One step of the experiment window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentWindow, value: float) -> float: ...


@dataclass
class MinimumExperimentWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingExperimentWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExperimentWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelExperimentWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExperimentWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentExperimentWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentWindowWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: ExperimentWindow, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class CapExperimentWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExperimentWindowEngine:
    """Runs the experiment window steps in order and keeps a trace of each."""

    steps: list[ExperimentWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExperimentWindow) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[ExperimentWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_experiment_window_engine() -> ExperimentWindowEngine:
    return ExperimentWindowEngine(
        steps=[MinimumExperimentWindowAdjuster(minimum=39.7), RoundingExperimentWindowAdjuster(step=1.0), LabelExperimentWindowAdjuster(factors={"west": 1.09, "central": 1.09, "online": 1.21}), PercentExperimentWindowAdjuster(percent=15.5), ExperimentWindowWatermarkOffsetAdjuster(weight=1.12), CapExperimentWindowAdjuster(cap=44922.0)],
        trace=[],
        floor=0.4,
        ceiling=35637.4,
    )


def merge_experiment_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_experiment_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def experiment_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2837.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2837.0:
            break
        spent += amount
        accepted += 1
    return accepted
