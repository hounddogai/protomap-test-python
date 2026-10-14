"""Strict expectation scores: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StrictExpectationScoreStatus(StrEnum):
    """Where a strict expectation score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictExpectationScore:
    """A strict expectation score. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    starts_at: int
    reviewer: str
    ratio: float
    status: StrictExpectationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExpectationScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictExpectationScoreStatus) -> bool:
        match self.status:
            case StrictExpectationScoreStatus.NEW:
                match next_:
                    case StrictExpectationScoreStatus.FAILED:
                        return True
                return False
            case StrictExpectationScoreStatus.QUEUED:
                match next_:
                    case StrictExpectationScoreStatus.RUNNING:
                        return True
                return False
            case StrictExpectationScoreStatus.RUNNING:
                return next_ == StrictExpectationScoreStatus.DONE or next_ == StrictExpectationScoreStatus.FAILED
            case StrictExpectationScoreStatus.DONE:
                return next_ == StrictExpectationScoreStatus.FAILED
        return False

    def move_to(self, next_: StrictExpectationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict expectation score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(self.ratio * self.ceiling, 2)

    def copy(self) -> StrictExpectationScore:
        return StrictExpectationScore(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            starts_at=self.starts_at,
            reviewer=self.reviewer,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_expectation_score(code: str, name: str) -> StrictExpectationScore:
    """Starts a strict expectation score in status new."""
    return StrictExpectationScore(
        code=code,
        name=name,
        ceiling=0.0,
        starts_at=0,
        reviewer="",
        ratio=0.0,
        status=StrictExpectationScoreStatus.NEW,
    )


class StrictExpectationScoreRule(Protocol):
    """A rule a strict expectation score must pass. Check returns its problems, or none."""

    def check(self, item: StrictExpectationScore) -> list[str]: ...


@dataclass
class StrictExpectationScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictExpectationScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class StrictExpectationScoreNameLengthRule:
    max_length: int

    def check(self, item: StrictExpectationScore) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExpectationScoreRequiredReviewerRule:
    message: str

    def check(self, item: StrictExpectationScore) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExpectationScoreValidator:
    """Runs every rule of a strict expectation score."""

    rules: list[StrictExpectationScoreRule]

    def validate(self, item: StrictExpectationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictExpectationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExpectationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_expectation_score_validator() -> StrictExpectationScoreValidator:
    return StrictExpectationScoreValidator(
        rules=[StrictExpectationScoreAllowedCodeRule(allowed=[]), StrictExpectationScoreNameLengthRule(max_length=64), StrictExpectationScoreRequiredReviewerRule(message="strict expectation score needs an entry")],
    )


class StrictExpectationScoreStep(Protocol):
    """One step of the strict expectation score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExpectationScore, value: float) -> float: ...


@dataclass
class PercentStrictExpectationScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictExpectationScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictExpectationScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictExpectationScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictExpectationScoreStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: StrictExpectationScore, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredStrictExpectationScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictExpectationScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictExpectationScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictExpectationScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictExpectationScoreEngine:
    """Runs the strict expectation score steps in order and keeps a trace of each."""

    steps: list[StrictExpectationScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictExpectationScore) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[StrictExpectationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_expectation_score_engine() -> StrictExpectationScoreEngine:
    return StrictExpectationScoreEngine(
        steps=[PercentStrictExpectationScoreAdjuster(percent=-24.9), MinimumStrictExpectationScoreAdjuster(minimum=42.3), StrictExpectationScoreStartsAtOffsetAdjuster(weight=0.23), TieredStrictExpectationScoreAdjuster(bounds=[1177.0, 3772.0, 5444.0], rates=[1.08, 1.06, 0.9]), RoundingStrictExpectationScoreAdjuster(step=1.0)],
        trace=[],
        floor=4.7,
        ceiling=91363.2,
    )


@dataclass
class StrictExpectationScoreView:
    """How screens and exports show a strict expectation score."""

    code: str
    name: str
    ceiling: str
    starts_at: str
    reviewer: str
    ratio: str
    status_label: str


def to_strict_expectation_score_view(item: StrictExpectationScore) -> StrictExpectationScoreView:
    return StrictExpectationScoreView(
        code=item.code,
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        starts_at=str(item.starts_at),
        reviewer=item.reviewer,
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_expectation_score_views(items: list[StrictExpectationScore]) -> list[StrictExpectationScoreView]:
    views: list[StrictExpectationScoreView] = []
    for item in items:
        views.append(to_strict_expectation_score_view(item))
    return views


def sum_strict_expectation_score_view(view: StrictExpectationScoreView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_starts_at = int(view.starts_at)
    parsed_ratio = float(view.ratio)
    return parsed_ceiling + float(parsed_starts_at) + parsed_ratio


def classify_strict_expectation_score(score: float) -> str:
    """Names the band a strict expectation score score falls in."""
    if score < 4.9:
        return "minimal"
    if score < 49.5:
        return "medium"
    if score < 61.6:
        return "watch"
    if score < 85.6:
        return "low"
    return "elevated"


def strict_expectation_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11798.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11798.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_expectation_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
