"""Throttle groups: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ThrottleGroupStatus(StrEnum):
    """Where a throttle group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ThrottleGroup:
    """The record of a throttle group and its current status."""

    code: str
    label: str
    checksum: str
    title: str
    pinned: bool
    window_days: int
    partition: str
    column: str
    status: ThrottleGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ThrottleGroupStatus) -> bool:
        match self.status:
            case ThrottleGroupStatus.NEW:
                match next_:
                    case ThrottleGroupStatus.QUEUED | ThrottleGroupStatus.RUNNING:
                        return True
                return False
            case ThrottleGroupStatus.QUEUED:
                match next_:
                    case ThrottleGroupStatus.RUNNING | ThrottleGroupStatus.FAILED:
                        return True
                return False
            case ThrottleGroupStatus.RUNNING:
                return next_ == ThrottleGroupStatus.DONE
            case ThrottleGroupStatus.DONE:
                return next_ == ThrottleGroupStatus.FAILED
        return False

    def move_to(self, next_: ThrottleGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> ThrottleGroup:
        return ThrottleGroup(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            title=self.title,
            pinned=self.pinned,
            window_days=self.window_days,
            partition=self.partition,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_throttle_group(code: str, label: str) -> ThrottleGroup:
    """Starts a throttle group in status new."""
    return ThrottleGroup(
        code=code,
        label=label,
        checksum="",
        title="",
        pinned=False,
        window_days=0,
        partition="",
        column="",
        status=ThrottleGroupStatus.NEW,
    )


class ThrottleGroupRule(Protocol):
    """A rule a throttle group must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleGroup) -> list[str]: ...


@dataclass
class ThrottleGroupWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleGroup) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class ThrottleGroupChecksumLengthRule:
    max_length: int

    def check(self, item: ThrottleGroup) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleGroupRequiredLabelRule:
    message: str

    def check(self, item: ThrottleGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleGroupPinnedGuardRule:
    limit: int

    def check(self, item: ThrottleGroup) -> list[str]:
        if item.pinned and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ThrottleGroupTitleLengthRule:
    max_length: int

    def check(self, item: ThrottleGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleGroupValidator:
    """Runs every rule of a throttle group."""

    rules: list[ThrottleGroupRule]

    def validate(self, item: ThrottleGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_group_validator() -> ThrottleGroupValidator:
    return ThrottleGroupValidator(
        rules=[ThrottleGroupWindowDaysRangeRule(min=64, max=80), ThrottleGroupChecksumLengthRule(max_length=32), ThrottleGroupRequiredLabelRule(message="throttle group needs a value"), ThrottleGroupPinnedGuardRule(limit=86400), ThrottleGroupTitleLengthRule(max_length=80)],
    )


class ThrottleGroupStep(Protocol):
    """One step of the throttle group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleGroup, value: float) -> float: ...


@dataclass
class TieredThrottleGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelThrottleGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ThrottleGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentThrottleGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumThrottleGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingThrottleGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ThrottleGroupEngine:
    """Runs the throttle group steps in order and keeps a trace of each."""

    steps: list[ThrottleGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ThrottleGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_throttle_group_engine() -> ThrottleGroupEngine:
    return ThrottleGroupEngine(
        steps=[TieredThrottleGroupAdjuster(bounds=[235.0, 3950.0], rates=[1.14, 0.83]), LabelThrottleGroupAdjuster(factors={"north": 0.81, "east": 0.81}), PercentThrottleGroupAdjuster(percent=-5.7), MinimumThrottleGroupAdjuster(minimum=20.8), RoundingThrottleGroupAdjuster(step=0.05)],
        trace=[],
        floor=2.7,
        ceiling=79923.0,
    )


def throttle_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_throttle_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_throttle_group_code(code: str) -> str:
    """Puts a throttle group code in its canonical TG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TG-"):
        return clean
    return f"TG-{clean.replace(' ', '-')}"


def throttle_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65063.0:
            break
        spent += amount
        accepted += 1
    return accepted
