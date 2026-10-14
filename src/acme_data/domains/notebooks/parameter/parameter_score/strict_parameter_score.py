"""Strict parameter scores: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictParameterScoreStatus(StrEnum):
    """Where a strict parameter score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictParameterScore:
    """The record of a strict parameter score and its current status."""

    code: str
    title: str
    locale: str
    starts_at: int
    version: int
    partition: str
    quantity: int
    summary: str
    score: float
    status: StrictParameterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictParameterScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictParameterScoreStatus) -> bool:
        match self.status:
            case StrictParameterScoreStatus.PLANNED:
                return next_ == StrictParameterScoreStatus.SCHEDULED or next_ == StrictParameterScoreStatus.CANCELLED
            case StrictParameterScoreStatus.SCHEDULED:
                match next_:
                    case StrictParameterScoreStatus.IN_PROGRESS | StrictParameterScoreStatus.CANCELLED:
                        return True
                return False
            case StrictParameterScoreStatus.IN_PROGRESS:
                return next_ == StrictParameterScoreStatus.COMPLETED or next_ == StrictParameterScoreStatus.CANCELLED
            case StrictParameterScoreStatus.COMPLETED:
                match next_:
                    case StrictParameterScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictParameterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict parameter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_value(self) -> float:
        return round(float(self.starts_at) * float(self.quantity), 2)

    def copy(self) -> StrictParameterScore:
        return StrictParameterScore(
            code=self.code,
            title=self.title,
            locale=self.locale,
            starts_at=self.starts_at,
            version=self.version,
            partition=self.partition,
            quantity=self.quantity,
            summary=self.summary,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_parameter_score(code: str, title: str) -> StrictParameterScore:
    """Starts a strict parameter score in status planned."""
    return StrictParameterScore(
        code=code,
        title=title,
        locale="",
        starts_at=0,
        version=0,
        partition="",
        quantity=0,
        summary="",
        score=0.0,
        status=StrictParameterScoreStatus.PLANNED,
    )


class StrictParameterScoreRule(Protocol):
    """A rule a strict parameter score must pass. Check returns its problems, or none."""

    def check(self, item: StrictParameterScore) -> list[str]: ...


@dataclass
class StrictParameterScoreTitleLengthRule:
    max_length: int

    def check(self, item: StrictParameterScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictParameterScoreRequiredPartitionRule:
    message: str

    def check(self, item: StrictParameterScore) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictParameterScoreQuantityRangeRule:
    min: int
    max: int

    def check(self, item: StrictParameterScore) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class StrictParameterScoreLocaleLengthRule:
    max_length: int

    def check(self, item: StrictParameterScore) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictParameterScoreScoreRangeRule:
    min: float
    max: float

    def check(self, item: StrictParameterScore) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictParameterScoreValidator:
    """Runs every rule of a strict parameter score."""

    rules: list[StrictParameterScoreRule]

    def validate(self, item: StrictParameterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictParameterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictParameterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_parameter_score_validator() -> StrictParameterScoreValidator:
    return StrictParameterScoreValidator(
        rules=[StrictParameterScoreTitleLengthRule(max_length=16), StrictParameterScoreRequiredPartitionRule(message="strict parameter score needs a value"), StrictParameterScoreQuantityRangeRule(min=80, max=86400), StrictParameterScoreLocaleLengthRule(max_length=1000), StrictParameterScoreScoreRangeRule(min=4.4, max=3495.4)],
    )


class StrictParameterScoreStep(Protocol):
    """One step of the strict parameter score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictParameterScore, value: float) -> float: ...


@dataclass
class RoundingStrictParameterScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictParameterScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStrictParameterScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictParameterScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictParameterScoreStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: StrictParameterScore, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class StrictParameterScoreEngine:
    """Runs the strict parameter score steps in order and keeps a trace of each."""

    steps: list[StrictParameterScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictParameterScore) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[StrictParameterScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_parameter_score_engine() -> StrictParameterScoreEngine:
    return StrictParameterScoreEngine(
        steps=[RoundingStrictParameterScoreAdjuster(step=0.1), PercentStrictParameterScoreAdjuster(percent=-20.0), StrictParameterScoreStartsAtOffsetAdjuster(weight=1.43)],
        trace=[],
        floor=1.2,
        ceiling=95669.6,
    )


@dataclass
class StrictParameterScoreView:
    """How screens and exports show a strict parameter score."""

    code: str
    title: str
    locale: str
    starts_at: str
    version: str
    partition: str
    quantity: str
    summary: str
    score_text: str
    status_label: str


def to_strict_parameter_score_view(item: StrictParameterScore) -> StrictParameterScoreView:
    return StrictParameterScoreView(
        code=truncate(item.code, 64),
        title=item.title,
        locale=item.locale,
        starts_at=str(item.starts_at),
        version=str(item.version),
        partition=item.partition,
        quantity=str(item.quantity),
        summary=item.summary,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_parameter_score_views(items: list[StrictParameterScore]) -> list[StrictParameterScoreView]:
    views: list[StrictParameterScoreView] = []
    for item in items:
        views.append(to_strict_parameter_score_view(item))
    return views


def sum_strict_parameter_score_view(view: StrictParameterScoreView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_version = int(view.version)
    parsed_quantity = int(view.quantity)
    return float(parsed_starts_at) + float(parsed_version) + float(parsed_quantity)


def strict_parameter_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59553.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59553.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_parameter_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_parameter_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
