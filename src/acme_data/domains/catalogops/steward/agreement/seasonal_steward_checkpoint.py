"""Seasonal steward checkpoints: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalStewardCheckpointStatus(StrEnum):
    """Where a seasonal steward checkpoint is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalStewardCheckpoint:
    """One seasonal steward checkpoint, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    threshold: float
    row_count: int
    retries: int
    amount: float
    window_days: int
    status: SeasonalStewardCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStewardCheckpointStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalStewardCheckpointStatus) -> bool:
        match self.status:
            case SeasonalStewardCheckpointStatus.PLANNED:
                match next_:
                    case SeasonalStewardCheckpointStatus.CANCELLED:
                        return True
                return False
            case SeasonalStewardCheckpointStatus.SCHEDULED:
                return next_ == SeasonalStewardCheckpointStatus.CANCELLED
            case SeasonalStewardCheckpointStatus.IN_PROGRESS:
                match next_:
                    case SeasonalStewardCheckpointStatus.COMPLETED:
                        return True
                return False
            case SeasonalStewardCheckpointStatus.COMPLETED:
                return next_ == SeasonalStewardCheckpointStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalStewardCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal steward checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'seasonal steward checkpoint'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.window_days) - self.amount, 2)

    def copy(self) -> SeasonalStewardCheckpoint:
        return SeasonalStewardCheckpoint(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            threshold=self.threshold,
            row_count=self.row_count,
            retries=self.retries,
            amount=self.amount,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_steward_checkpoint(code: str, label: str) -> SeasonalStewardCheckpoint:
    """Starts a seasonal steward checkpoint in status planned."""
    return SeasonalStewardCheckpoint(
        code=code,
        label=label,
        created_at=0,
        threshold=0.0,
        row_count=0,
        retries=0,
        amount=0.0,
        window_days=0,
        status=SeasonalStewardCheckpointStatus.PLANNED,
    )


class SeasonalStewardCheckpointRule(Protocol):
    """A rule a seasonal steward checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStewardCheckpoint) -> list[str]: ...


@dataclass
class SeasonalStewardCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalStewardCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalStewardCheckpointRequiredCodeRule:
    message: str

    def check(self, item: SeasonalStewardCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStewardCheckpointRequiredLabelRule:
    message: str

    def check(self, item: SeasonalStewardCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStewardCheckpointValidator:
    """Runs every rule of a seasonal steward checkpoint."""

    rules: list[SeasonalStewardCheckpointRule]

    def validate(self, item: SeasonalStewardCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalStewardCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStewardCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_steward_checkpoint_validator() -> SeasonalStewardCheckpointValidator:
    return SeasonalStewardCheckpointValidator(
        rules=[SeasonalStewardCheckpointCodePrefixRule(prefix="X"), SeasonalStewardCheckpointRequiredCodeRule(message="seasonal steward checkpoint needs an entry"), SeasonalStewardCheckpointRequiredLabelRule(message="seasonal steward checkpoint needs a value")],
    )


class SeasonalStewardCheckpointAdjuster(Protocol):
    """One step of the seasonal steward checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalStewardCheckpoint, value: float) -> float: ...


@dataclass
class SeasonalStewardCheckpointThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SeasonalStewardCheckpoint, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RoundingSeasonalStewardCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalStewardCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSeasonalStewardCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalStewardCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalStewardCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalStewardCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalStewardCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalStewardCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalStewardCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalStewardCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalStewardCheckpointEngine:
    """Runs the seasonal steward checkpoint steps in order and keeps a trace of each."""

    steps: list[SeasonalStewardCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalStewardCheckpoint) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalStewardCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_steward_checkpoint_engine() -> SeasonalStewardCheckpointEngine:
    return SeasonalStewardCheckpointEngine(
        steps=[SeasonalStewardCheckpointThresholdOffsetAdjuster(weight=1.29), RoundingSeasonalStewardCheckpointAdjuster(step=0.5), MinimumSeasonalStewardCheckpointAdjuster(minimum=43.9), TieredSeasonalStewardCheckpointAdjuster(bounds=[3939.0, 6317.0], rates=[0.85, 1.16]), CapSeasonalStewardCheckpointAdjuster(cap=12350.0), PercentSeasonalStewardCheckpointAdjuster(percent=-19.9)],
        trace=[],
        floor=0.4,
        ceiling=87297.0,
    )


@dataclass
class SeasonalStewardCheckpointView:
    """How screens and exports show a seasonal steward checkpoint."""

    code: str
    label: str
    created_at: str
    threshold_text: str
    row_count: str
    retries: str
    amount: str
    window_days: str
    status_label: str


def to_seasonal_steward_checkpoint_view(item: SeasonalStewardCheckpoint) -> SeasonalStewardCheckpointView:
    return SeasonalStewardCheckpointView(
        code=item.code,
        label=item.label,
        created_at=str(item.created_at),
        threshold_text=format(item.threshold, ".2f"),
        row_count=str(item.row_count),
        retries=str(item.retries),
        amount=format(item.amount, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_steward_checkpoint_views(
    items: list[SeasonalStewardCheckpoint],
) -> list[SeasonalStewardCheckpointView]:
    views: list[SeasonalStewardCheckpointView] = []
    for item in items:
        views.append(to_seasonal_steward_checkpoint_view(item))
    return views


def sum_seasonal_steward_checkpoint_view(view: SeasonalStewardCheckpointView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_threshold = float(view.threshold_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_created_at) + parsed_threshold + float(parsed_row_count)


def classify_seasonal_steward_checkpoint(score: float) -> str:
    """Names the band a seasonal steward checkpoint score falls in."""
    if score < 15.9:
        return "elevated"
    if score < 82.5:
        return "ok"
    return "critical"


def seasonal_steward_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 732.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 732.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_steward_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_steward_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
