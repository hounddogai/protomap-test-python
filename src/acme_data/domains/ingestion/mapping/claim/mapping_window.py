"""Mapping windows: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class MappingWindowStatus(StrEnum):
    """Where a mapping window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MappingWindow:
    """One mapping window, with what the planners need to act on it."""

    code: str
    label: str
    score: float
    channel: str
    segment: str
    floor_value: float
    unit: str
    updated_at: int
    owner_team: str
    window_days: int
    currency: str
    status: MappingWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MappingWindowStatus) -> bool:
        match self.status:
            case MappingWindowStatus.IDLE:
                match next_:
                    case MappingWindowStatus.READY:
                        return True
                return False
            case MappingWindowStatus.WARMING:
                return next_ == MappingWindowStatus.DRAINING or next_ == MappingWindowStatus.STOPPED
            case MappingWindowStatus.READY:
                match next_:
                    case MappingWindowStatus.DRAINING | MappingWindowStatus.STOPPED:
                        return True
                return False
            case MappingWindowStatus.DRAINING:
                match next_:
                    case MappingWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'mapping window'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.updated_at) * self.score, 2)

    def copy(self) -> MappingWindow:
        return MappingWindow(
            code=self.code,
            label=self.label,
            score=self.score,
            channel=self.channel,
            segment=self.segment,
            floor_value=self.floor_value,
            unit=self.unit,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            window_days=self.window_days,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_mapping_window(code: str, label: str) -> MappingWindow:
    """Starts a mapping window in status idle."""
    return MappingWindow(
        code=code,
        label=label,
        score=0.0,
        channel="",
        segment="",
        floor_value=0.0,
        unit="",
        updated_at=0,
        owner_team="",
        window_days=0,
        currency="",
        status=MappingWindowStatus.IDLE,
    )


class MappingWindowRule(Protocol):
    """A rule a mapping window must pass. Check returns its problems, or none."""

    def check(self, item: MappingWindow) -> list[str]: ...


@dataclass
class MappingWindowScoreRangeRule:
    min: float
    max: float

    def check(self, item: MappingWindow) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class MappingWindowCodeLengthRule:
    max_length: int

    def check(self, item: MappingWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingWindowLabelLengthRule:
    max_length: int

    def check(self, item: MappingWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingWindowCodePrefixRule:
    prefix: str

    def check(self, item: MappingWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingWindowValidator:
    """Runs every rule of a mapping window."""

    rules: list[MappingWindowRule]

    def validate(self, item: MappingWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_window_validator() -> MappingWindowValidator:
    return MappingWindowValidator(
        rules=[MappingWindowScoreRangeRule(min=7.9, max=371.9), MappingWindowCodeLengthRule(max_length=3600), MappingWindowLabelLengthRule(max_length=32), MappingWindowCodePrefixRule(prefix="ACM")],
    )


class MappingWindowStep(Protocol):
    """One step of the mapping window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingWindow, value: float) -> float: ...


@dataclass
class MinimumMappingWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentMappingWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMappingWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMappingWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingWindowScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: MappingWindow, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MappingWindowEngine:
    """Runs the mapping window steps in order and keeps a trace of each."""

    steps: list[MappingWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MappingWindow) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_mapping_window_engine(flags: Registry) -> MappingWindowEngine:
    return MappingWindowEngine(
        steps=[MinimumMappingWindowAdjuster(minimum=49.8), PercentMappingWindowAdjuster(percent=-22.8), RoundingMappingWindowAdjuster(step=0.25), FlaggedMappingWindowAdjuster(flags=flags, flag="mapping-window-weighted", percent=3.0), MappingWindowScoreOffsetAdjuster(weight=0.45)],
        trace=[],
        floor=4.9,
        ceiling=78602.5,
    )


def mapping_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def mapping_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
