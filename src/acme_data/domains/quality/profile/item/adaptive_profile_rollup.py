"""Adaptive profile rollups: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AdaptiveProfileRollupStatus(StrEnum):
    """Where a adaptive profile rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveProfileRollup:
    """One adaptive profile rollup, with what the planners need to act on it."""

    code: str
    title: str
    discount: float
    capacity: int
    schema_version: int
    status: AdaptiveProfileRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveProfileRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveProfileRollupStatus) -> bool:
        match self.status:
            case AdaptiveProfileRollupStatus.IDLE:
                match next_:
                    case AdaptiveProfileRollupStatus.WARMING | AdaptiveProfileRollupStatus.STOPPED:
                        return True
                return False
            case AdaptiveProfileRollupStatus.WARMING:
                return next_ == AdaptiveProfileRollupStatus.READY
            case AdaptiveProfileRollupStatus.READY:
                return next_ == AdaptiveProfileRollupStatus.DRAINING or next_ == AdaptiveProfileRollupStatus.STOPPED
            case AdaptiveProfileRollupStatus.DRAINING:
                return next_ == AdaptiveProfileRollupStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveProfileRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive profile rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'adaptive profile rollup'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.discount - float(self.capacity), 2)

    def copy(self) -> AdaptiveProfileRollup:
        return AdaptiveProfileRollup(
            code=self.code,
            title=self.title,
            discount=self.discount,
            capacity=self.capacity,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_profile_rollup(code: str, title: str) -> AdaptiveProfileRollup:
    """Starts a adaptive profile rollup in status idle."""
    return AdaptiveProfileRollup(
        code=code,
        title=title,
        discount=0.0,
        capacity=0,
        schema_version=0,
        status=AdaptiveProfileRollupStatus.IDLE,
    )


class AdaptiveProfileRollupRule(Protocol):
    """A rule a adaptive profile rollup must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveProfileRollup) -> list[str]: ...


@dataclass
class AdaptiveProfileRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveProfileRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class AdaptiveProfileRollupRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveProfileRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileRollupRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveProfileRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfileRollupValidator:
    """Runs every rule of a adaptive profile rollup."""

    rules: list[AdaptiveProfileRollupRule]

    def validate(self, item: AdaptiveProfileRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveProfileRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveProfileRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_profile_rollup_validator() -> AdaptiveProfileRollupValidator:
    return AdaptiveProfileRollupValidator(
        rules=[AdaptiveProfileRollupAllowedCodeRule(allowed=["global", "pending"]), AdaptiveProfileRollupRequiredCodeRule(message="adaptive profile rollup needs this field"), AdaptiveProfileRollupRequiredTitleRule(message="adaptive profile rollup needs an entry")],
    )


class AdaptiveProfileRollupStep(Protocol):
    """One step of the adaptive profile rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveProfileRollup, value: float) -> float: ...


@dataclass
class TieredAdaptiveProfileRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveProfileRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveProfileRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveProfileRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleAdaptiveProfileRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveProfileRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveProfileRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveProfileRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveProfileRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveProfileRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveProfileRollupEngine:
    """Runs the adaptive profile rollup steps in order and keeps a trace of each."""

    steps: list[AdaptiveProfileRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveProfileRollup) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[AdaptiveProfileRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_profile_rollup_engine() -> AdaptiveProfileRollupEngine:
    return AdaptiveProfileRollupEngine(
        steps=[TieredAdaptiveProfileRollupAdjuster(bounds=[1068.0, 9379.0], rates=[0.81, 0.9]), PercentAdaptiveProfileRollupAdjuster(percent=24.6), TitleAdaptiveProfileRollupAdjuster(factors={"west": 1.27, "online": 0.74, "north": 1.05}), RoundingAdaptiveProfileRollupAdjuster(step=0.1), CapAdaptiveProfileRollupAdjuster(cap=39855.0)],
        trace=[],
        floor=4.3,
        ceiling=89658.7,
    )


def adaptive_profile_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95551.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95551.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_adaptive_profile_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
