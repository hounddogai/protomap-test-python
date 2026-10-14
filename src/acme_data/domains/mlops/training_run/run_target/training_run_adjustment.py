"""Training run adjustments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class TrainingRunAdjustmentStatus(StrEnum):
    """Where a training run adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TrainingRunAdjustment:
    """One training run adjustment, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    timezone: str
    sample_rate: float
    status: TrainingRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunAdjustmentStatus) -> bool:
        match self.status:
            case TrainingRunAdjustmentStatus.OPEN:
                return next_ == TrainingRunAdjustmentStatus.ARCHIVED
            case TrainingRunAdjustmentStatus.IN_REVIEW:
                match next_:
                    case TrainingRunAdjustmentStatus.REOPENED | TrainingRunAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case TrainingRunAdjustmentStatus.RESOLVED:
                return next_ == TrainingRunAdjustmentStatus.REOPENED or next_ == TrainingRunAdjustmentStatus.ARCHIVED
            case TrainingRunAdjustmentStatus.REOPENED:
                match next_:
                    case TrainingRunAdjustmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.sample_rate + float(self.sequence), 2)

    def copy(self) -> TrainingRunAdjustment:
        return TrainingRunAdjustment(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            timezone=self.timezone,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_adjustment(code: str, name: str) -> TrainingRunAdjustment:
    """Starts a training run adjustment in status open."""
    return TrainingRunAdjustment(
        code=code,
        name=name,
        sequence=0,
        timezone="",
        sample_rate=0.0,
        status=TrainingRunAdjustmentStatus.OPEN,
    )


class TrainingRunAdjustmentRule(Protocol):
    """A rule a training run adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunAdjustment) -> list[str]: ...


@dataclass
class TrainingRunAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAdjustmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunAdjustment) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunAdjustmentRequiredNameRule:
    message: str

    def check(self, item: TrainingRunAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAdjustmentValidator:
    """Runs every rule of a training run adjustment."""

    rules: list[TrainingRunAdjustmentRule]

    def validate(self, item: TrainingRunAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_adjustment_validator() -> TrainingRunAdjustmentValidator:
    return TrainingRunAdjustmentValidator(
        rules=[TrainingRunAdjustmentCodePrefixRule(prefix="OPS"), TrainingRunAdjustmentRequiredCodeRule(message="training run adjustment needs a value"), TrainingRunAdjustmentSequenceRangeRule(min=64, max=86400), TrainingRunAdjustmentRequiredNameRule(message="training run adjustment needs a value")],
    )


class TrainingRunAdjustmentStep(Protocol):
    """One step of the training run adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunAdjustment, value: float) -> float: ...


@dataclass
class TrainingRunAdjustmentSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: TrainingRunAdjustment, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class PercentTrainingRunAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTrainingRunAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TrainingRunAdjustmentEngine:
    """Runs the training run adjustment steps in order and keeps a trace of each."""

    steps: list[TrainingRunAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TrainingRunAdjustment) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_training_run_adjustment_engine() -> TrainingRunAdjustmentEngine:
    return TrainingRunAdjustmentEngine(
        steps=[TrainingRunAdjustmentSampleRateOffsetAdjuster(weight=0.16), PercentTrainingRunAdjustmentAdjuster(percent=-10.5), MinimumTrainingRunAdjustmentAdjuster(minimum=25.4)],
        trace=[],
        floor=3.4,
        ceiling=72551.5,
    )


def normalize_training_run_adjustment_code(code: str) -> str:
    """Puts a training run adjustment code in its canonical TRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRA-"):
        return clean
    return f"TRA-{clean.replace(' ', '-')}"


def training_run_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
