"""Rule set cycles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RuleSetCycleStatus(StrEnum):
    """Where a rule set cycle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RuleSetCycle:
    """The record of a rule set cycle and its current status."""

    code: str
    name: str
    country: str
    capacity: int
    model_id: str
    status: RuleSetCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetCycleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RuleSetCycleStatus) -> bool:
        match self.status:
            case RuleSetCycleStatus.NEW:
                match next_:
                    case RuleSetCycleStatus.RUNNING:
                        return True
                return False
            case RuleSetCycleStatus.QUEUED:
                return next_ == RuleSetCycleStatus.RUNNING
            case RuleSetCycleStatus.RUNNING:
                match next_:
                    case RuleSetCycleStatus.FAILED:
                        return True
                return False
            case RuleSetCycleStatus.DONE:
                match next_:
                    case RuleSetCycleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> RuleSetCycle:
        return RuleSetCycle(
            code=self.code,
            name=self.name,
            country=self.country,
            capacity=self.capacity,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rule_set_cycle(code: str, name: str) -> RuleSetCycle:
    """Starts a rule set cycle in status new."""
    return RuleSetCycle(code=code, name=name, country="", capacity=0, model_id="", status=RuleSetCycleStatus.NEW)


class RuleSetCycleRule(Protocol):
    """A rule a rule set cycle must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetCycle) -> list[str]: ...


@dataclass
class RuleSetCycleCountryLengthRule:
    max_length: int

    def check(self, item: RuleSetCycle) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetCycleRequiredCodeRule:
    message: str

    def check(self, item: RuleSetCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetCycleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RuleSetCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class RuleSetCycleValidator:
    """Runs every rule of a rule set cycle."""

    rules: list[RuleSetCycleRule]

    def validate(self, item: RuleSetCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_cycle_validator() -> RuleSetCycleValidator:
    return RuleSetCycleValidator(
        rules=[RuleSetCycleCountryLengthRule(max_length=120), RuleSetCycleRequiredCodeRule(message="rule set cycle needs a value"), RuleSetCycleAllowedCodeRule(allowed=["capped"])],
    )


class RuleSetCycleStep(Protocol):
    """One step of the rule set cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetCycle, value: float) -> float: ...


@dataclass
class CountryRuleSetCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RuleSetCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRuleSetCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRuleSetCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRuleSetCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRuleSetCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetCycleEngine:
    """Runs the rule set cycle steps in order and keeps a trace of each."""

    steps: list[RuleSetCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetCycle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_cycle_engine(flags: Registry) -> RuleSetCycleEngine:
    return RuleSetCycleEngine(
        steps=[CountryRuleSetCycleAdjuster(factors={"south": 0.76, "retail": 0.72}), RoundingRuleSetCycleAdjuster(step=0.25), PercentRuleSetCycleAdjuster(percent=-12.6), FlaggedRuleSetCycleAdjuster(flags=flags, flag="rule-set-cycle-scheduled", percent=0.6), MinimumRuleSetCycleAdjuster(minimum=6.2)],
        trace=[],
        floor=3.7,
        ceiling=77007.5,
    )


def rule_set_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rule_set_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
