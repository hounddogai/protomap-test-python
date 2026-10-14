"""Regional metric estimates: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalMetricEstimateStatus(StrEnum):
    """Where a regional metric estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalMetricEstimate:
    """One regional metric estimate, with what the planners need to act on it."""

    code: str
    name: str
    title: str
    margin: float
    batch_size: int
    ceiling: float
    minimum: float
    model_id: str
    floor_value: float
    status: RegionalMetricEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricEstimateStatus) -> bool:
        match self.status:
            case RegionalMetricEstimateStatus.OPEN:
                match next_:
                    case RegionalMetricEstimateStatus.IN_REVIEW:
                        return True
                return False
            case RegionalMetricEstimateStatus.IN_REVIEW:
                return next_ == RegionalMetricEstimateStatus.REOPENED or next_ == RegionalMetricEstimateStatus.ARCHIVED
            case RegionalMetricEstimateStatus.RESOLVED:
                return next_ == RegionalMetricEstimateStatus.ARCHIVED
            case RegionalMetricEstimateStatus.REOPENED:
                return next_ == RegionalMetricEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalMetricEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(self.ceiling + self.floor_value, 2)

    def copy(self) -> RegionalMetricEstimate:
        return RegionalMetricEstimate(
            code=self.code,
            name=self.name,
            title=self.title,
            margin=self.margin,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            minimum=self.minimum,
            model_id=self.model_id,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_metric_estimate(code: str, name: str) -> RegionalMetricEstimate:
    """Starts a regional metric estimate in status open."""
    return RegionalMetricEstimate(
        code=code,
        name=name,
        title="",
        margin=0.0,
        batch_size=0,
        ceiling=0.0,
        minimum=0.0,
        model_id="",
        floor_value=0.0,
        status=RegionalMetricEstimateStatus.OPEN,
    )


class RegionalMetricEstimateRule(Protocol):
    """A rule a regional metric estimate must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricEstimate) -> list[str]: ...


@dataclass
class RegionalMetricEstimateCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMetricEstimate) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class RegionalMetricEstimateAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalMetricEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class RegionalMetricEstimateModelIdLengthRule:
    max_length: int

    def check(self, item: RegionalMetricEstimate) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricEstimateCodeLengthRule:
    max_length: int

    def check(self, item: RegionalMetricEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricEstimateValidator:
    """Runs every rule of a regional metric estimate."""

    rules: list[RegionalMetricEstimateRule]

    def validate(self, item: RegionalMetricEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMetricEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_estimate_validator() -> RegionalMetricEstimateValidator:
    return RegionalMetricEstimateValidator(
        rules=[RegionalMetricEstimateCeilingRangeRule(min=6.8, max=207.9), RegionalMetricEstimateAllowedNameRule(allowed=["fallback"]), RegionalMetricEstimateModelIdLengthRule(max_length=80), RegionalMetricEstimateCodeLengthRule(max_length=64)],
    )


class RegionalMetricEstimateStep(Protocol):
    """One step of the regional metric estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMetricEstimate, value: float) -> float: ...


@dataclass
class RoundingRegionalMetricEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMetricEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalMetricEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalMetricEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalMetricEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalMetricEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalMetricEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalMetricEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalMetricEstimateEngine:
    """Runs the regional metric estimate steps in order and keeps a trace of each."""

    steps: list[RegionalMetricEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalMetricEstimate) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalMetricEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_metric_estimate_engine() -> RegionalMetricEstimateEngine:
    return RegionalMetricEstimateEngine(
        steps=[RoundingRegionalMetricEstimateAdjuster(step=0.5), PercentRegionalMetricEstimateAdjuster(percent=-7.5), CapRegionalMetricEstimateAdjuster(cap=14024.0), MinimumRegionalMetricEstimateAdjuster(minimum=23.0)],
        trace=[],
        floor=1.1,
        ceiling=22703.6,
    )


def merge_regional_metric_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_metric_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
