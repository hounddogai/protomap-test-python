"""Fallback rollback milestones: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackRollbackMilestoneStatus(StrEnum):
    """Where a fallback rollback milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackRollbackMilestone:
    """One fallback rollback milestone, with what the planners need to act on it."""

    code: str
    name: str
    revision: int
    amount: float
    threshold: float
    status: FallbackRollbackMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRollbackMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackRollbackMilestoneStatus) -> bool:
        match self.status:
            case FallbackRollbackMilestoneStatus.NEW:
                return next_ == FallbackRollbackMilestoneStatus.QUEUED or next_ == FallbackRollbackMilestoneStatus.DONE
            case FallbackRollbackMilestoneStatus.QUEUED:
                return next_ == FallbackRollbackMilestoneStatus.DONE or next_ == FallbackRollbackMilestoneStatus.FAILED
            case FallbackRollbackMilestoneStatus.RUNNING:
                return next_ == FallbackRollbackMilestoneStatus.DONE or next_ == FallbackRollbackMilestoneStatus.FAILED
            case FallbackRollbackMilestoneStatus.DONE:
                return next_ == FallbackRollbackMilestoneStatus.FAILED
        return False

    def move_to(self, next_: FallbackRollbackMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rollback milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) + self.threshold, 2)

    def copy(self) -> FallbackRollbackMilestone:
        return FallbackRollbackMilestone(
            code=self.code,
            name=self.name,
            revision=self.revision,
            amount=self.amount,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_rollback_milestone(code: str, name: str) -> FallbackRollbackMilestone:
    """Starts a fallback rollback milestone in status new."""
    return FallbackRollbackMilestone(
        code=code,
        name=name,
        revision=0,
        amount=0.0,
        threshold=0.0,
        status=FallbackRollbackMilestoneStatus.NEW,
    )


class FallbackRollbackMilestoneRule(Protocol):
    """A rule a fallback rollback milestone must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRollbackMilestone) -> list[str]: ...


@dataclass
class FallbackRollbackMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRollbackMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRollbackMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: FallbackRollbackMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRollbackMilestoneRevisionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackRollbackMilestone) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class FallbackRollbackMilestoneNameLengthRule:
    max_length: int

    def check(self, item: FallbackRollbackMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRollbackMilestoneAllowedNameRule:
    allowed: list[str]

    def check(self, item: FallbackRollbackMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class FallbackRollbackMilestoneValidator:
    """Runs every rule of a fallback rollback milestone."""

    rules: list[FallbackRollbackMilestoneRule]

    def validate(self, item: FallbackRollbackMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackRollbackMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRollbackMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rollback_milestone_validator() -> FallbackRollbackMilestoneValidator:
    return FallbackRollbackMilestoneValidator(
        rules=[FallbackRollbackMilestoneCodePrefixRule(prefix="Q"), FallbackRollbackMilestoneCodeLengthRule(max_length=1000), FallbackRollbackMilestoneRevisionRangeRule(min=255, max=1000), FallbackRollbackMilestoneNameLengthRule(max_length=3600), FallbackRollbackMilestoneAllowedNameRule(allowed=[])],
    )


class FallbackRollbackMilestoneModifier(Protocol):
    """One step of the fallback rollback milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRollbackMilestone, value: float) -> float: ...


@dataclass
class TieredFallbackRollbackMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackRollbackMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackRollbackMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackRollbackMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingFallbackRollbackMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRollbackMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackRollbackMilestoneEngine:
    """Runs the fallback rollback milestone steps in order and keeps a trace of each."""

    steps: list[FallbackRollbackMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackRollbackMilestone) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRollbackMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_rollback_milestone_engine() -> FallbackRollbackMilestoneEngine:
    return FallbackRollbackMilestoneEngine(
        steps=[TieredFallbackRollbackMilestoneAdjuster(bounds=[4847.0, 7605.0, 7771.0], rates=[1.2, 0.84, 1.18]), MinimumFallbackRollbackMilestoneAdjuster(minimum=34.5), RoundingFallbackRollbackMilestoneAdjuster(step=0.25)],
        trace=[],
        floor=1.0,
        ceiling=8487.5,
    )


def fallback_rollback_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def fallback_rollback_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def fallback_rollback_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68976.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68976.0:
            break
        spent += amount
        accepted += 1
    return accepted
