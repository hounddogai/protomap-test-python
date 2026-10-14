"""Adaptive connector rules: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveConnectorRuleStatus(StrEnum):
    """Where a adaptive connector rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveConnectorRule:
    """One adaptive connector rule, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    approved: bool
    external_ref: str
    status: AdaptiveConnectorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveConnectorRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveConnectorRuleStatus) -> bool:
        match self.status:
            case AdaptiveConnectorRuleStatus.NEW:
                return next_ == AdaptiveConnectorRuleStatus.QUEUED or next_ == AdaptiveConnectorRuleStatus.DONE
            case AdaptiveConnectorRuleStatus.QUEUED:
                match next_:
                    case AdaptiveConnectorRuleStatus.RUNNING | AdaptiveConnectorRuleStatus.DONE:
                        return True
                return False
            case AdaptiveConnectorRuleStatus.RUNNING:
                match next_:
                    case AdaptiveConnectorRuleStatus.FAILED:
                        return True
                return False
            case AdaptiveConnectorRuleStatus.DONE:
                match next_:
                    case AdaptiveConnectorRuleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveConnectorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive connector rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> AdaptiveConnectorRule:
        return AdaptiveConnectorRule(
            code=self.code,
            label=self.label,
            budget=self.budget,
            approved=self.approved,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_connector_rule(code: str, label: str) -> AdaptiveConnectorRule:
    """Starts a adaptive connector rule in status new."""
    return AdaptiveConnectorRule(
        code=code,
        label=label,
        budget=0.0,
        approved=False,
        external_ref="",
        status=AdaptiveConnectorRuleStatus.NEW,
    )


class AdaptiveConnectorRuleRule(Protocol):
    """A rule a adaptive connector rule must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveConnectorRule) -> list[str]: ...


@dataclass
class AdaptiveConnectorRuleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveConnectorRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveConnectorRuleBudgetRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveConnectorRule) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveConnectorRuleLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveConnectorRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveConnectorRuleCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveConnectorRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveConnectorRuleValidator:
    """Runs every rule of a adaptive connector rule."""

    rules: list[AdaptiveConnectorRuleRule]

    def validate(self, item: AdaptiveConnectorRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveConnectorRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveConnectorRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_connector_rule_validator() -> AdaptiveConnectorRuleValidator:
    return AdaptiveConnectorRuleValidator(
        rules=[AdaptiveConnectorRuleRequiredCodeRule(message="adaptive connector rule needs a value"), AdaptiveConnectorRuleBudgetRangeRule(min=9.7, max=170.8), AdaptiveConnectorRuleLabelLengthRule(max_length=1000), AdaptiveConnectorRuleCodePrefixRule(prefix="OPS")],
    )


class AdaptiveConnectorRuleFactor(Protocol):
    """One step of the adaptive connector rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveConnectorRule, value: float) -> float: ...


@dataclass
class PercentAdaptiveConnectorRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveConnectorRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveConnectorRuleBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: AdaptiveConnectorRule, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class CapAdaptiveConnectorRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveConnectorRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveConnectorRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveConnectorRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAdaptiveConnectorRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveConnectorRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveConnectorRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveConnectorRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveConnectorRuleEngine:
    """Runs the adaptive connector rule steps in order and keeps a trace of each."""

    steps: list[AdaptiveConnectorRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveConnectorRule) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveConnectorRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_connector_rule_engine(flags: Registry) -> AdaptiveConnectorRuleEngine:
    return AdaptiveConnectorRuleEngine(
        steps=[PercentAdaptiveConnectorRuleAdjuster(percent=14.3), AdaptiveConnectorRuleBudgetOffsetAdjuster(weight=0.9), CapAdaptiveConnectorRuleAdjuster(cap=10513.0), FlaggedAdaptiveConnectorRuleAdjuster(flags=flags, flag="adaptive-connector-rule-rolling", percent=8.9), RoundingAdaptiveConnectorRuleAdjuster(step=0.5), TieredAdaptiveConnectorRuleAdjuster(bounds=[4611.0, 5668.0, 6257.0, 6903.0], rates=[0.88, 0.89, 0.9, 1.1])],
        trace=[],
        floor=4.3,
        ceiling=12524.4,
    )


def adaptive_connector_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_adaptive_connector_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-connector-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_adaptive_connector_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_adaptive_connector_rule(score: float) -> str:
    """Names the band a adaptive connector rule score falls in."""
    if score < 35.9:
        return "minimal"
    if score < 78.5:
        return "critical"
    return "low"
