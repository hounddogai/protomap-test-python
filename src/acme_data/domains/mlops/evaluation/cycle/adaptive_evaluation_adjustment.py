"""Adaptive evaluation adjustments: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveEvaluationAdjustmentStatus(StrEnum):
    """Where a adaptive evaluation adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveEvaluationAdjustment:
    """A adaptive evaluation adjustment as the evaluation team keeps it."""

    code: str
    title: str
    archived: bool
    limit: int
    threshold: float
    partition: str
    description: str
    status: AdaptiveEvaluationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveEvaluationAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveEvaluationAdjustmentStatus) -> bool:
        match self.status:
            case AdaptiveEvaluationAdjustmentStatus.PLANNED:
                match next_:
                    case AdaptiveEvaluationAdjustmentStatus.IN_PROGRESS:
                        return True
                return False
            case AdaptiveEvaluationAdjustmentStatus.SCHEDULED:
                return next_ == AdaptiveEvaluationAdjustmentStatus.IN_PROGRESS
            case AdaptiveEvaluationAdjustmentStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveEvaluationAdjustmentStatus.COMPLETED | AdaptiveEvaluationAdjustmentStatus.CANCELLED:
                        return True
                return False
            case AdaptiveEvaluationAdjustmentStatus.COMPLETED:
                return next_ == AdaptiveEvaluationAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveEvaluationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive evaluation adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_total(self) -> float:
        return round(self.threshold * float(self.limit), 2)

    def copy(self) -> AdaptiveEvaluationAdjustment:
        return AdaptiveEvaluationAdjustment(
            code=self.code,
            title=self.title,
            archived=self.archived,
            limit=self.limit,
            threshold=self.threshold,
            partition=self.partition,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_evaluation_adjustment(code: str, title: str) -> AdaptiveEvaluationAdjustment:
    """Starts a adaptive evaluation adjustment in status planned."""
    return AdaptiveEvaluationAdjustment(
        code=code,
        title=title,
        archived=False,
        limit=0,
        threshold=0.0,
        partition="",
        description="",
        status=AdaptiveEvaluationAdjustmentStatus.PLANNED,
    )


class AdaptiveEvaluationAdjustmentRule(Protocol):
    """A rule a adaptive evaluation adjustment must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveEvaluationAdjustment) -> list[str]: ...


@dataclass
class AdaptiveEvaluationAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveEvaluationAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveEvaluationAdjustmentPartitionLengthRule:
    max_length: int

    def check(self, item: AdaptiveEvaluationAdjustment) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveEvaluationAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveEvaluationAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveEvaluationAdjustmentDescriptionLengthRule:
    max_length: int

    def check(self, item: AdaptiveEvaluationAdjustment) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveEvaluationAdjustmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveEvaluationAdjustment) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveEvaluationAdjustmentArchivedGuardRule:
    limit: int

    def check(self, item: AdaptiveEvaluationAdjustment) -> list[str]:
        if item.archived and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while archived"]
        return []


@dataclass
class AdaptiveEvaluationAdjustmentValidator:
    """Runs every rule of a adaptive evaluation adjustment."""

    rules: list[AdaptiveEvaluationAdjustmentRule]

    def validate(self, item: AdaptiveEvaluationAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveEvaluationAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveEvaluationAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_evaluation_adjustment_validator() -> AdaptiveEvaluationAdjustmentValidator:
    return AdaptiveEvaluationAdjustmentValidator(
        rules=[AdaptiveEvaluationAdjustmentTitleLengthRule(max_length=32), AdaptiveEvaluationAdjustmentPartitionLengthRule(max_length=16), AdaptiveEvaluationAdjustmentCodePrefixRule(prefix="Q"), AdaptiveEvaluationAdjustmentDescriptionLengthRule(max_length=3600), AdaptiveEvaluationAdjustmentThresholdRangeRule(min=9.9, max=2419.8), AdaptiveEvaluationAdjustmentArchivedGuardRule(limit=64)],
    )


class AdaptiveEvaluationAdjustmentFactor(Protocol):
    """One step of the adaptive evaluation adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveEvaluationAdjustment, value: float) -> float: ...


@dataclass
class TitleAdaptiveEvaluationAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveEvaluationAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveEvaluationAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveEvaluationAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveEvaluationAdjustmentThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: AdaptiveEvaluationAdjustment, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class AdaptiveEvaluationAdjustmentEngine:
    """Runs the adaptive evaluation adjustment steps in order and keeps a trace of each."""

    steps: list[AdaptiveEvaluationAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveEvaluationAdjustment) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[AdaptiveEvaluationAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_evaluation_adjustment_engine(flags: Registry) -> AdaptiveEvaluationAdjustmentEngine:
    return AdaptiveEvaluationAdjustmentEngine(
        steps=[TitleAdaptiveEvaluationAdjustmentAdjuster(factors={"north": 0.93, "west": 1.18}), FlaggedAdaptiveEvaluationAdjustmentAdjuster(flags=flags, flag="adaptive-evaluation-adjustment-rolling", percent=-2.9), AdaptiveEvaluationAdjustmentThresholdOffsetAdjuster(weight=1.78)],
        trace=[],
        floor=0.5,
        ceiling=62677.1,
    )


@dataclass
class AdaptiveEvaluationAdjustmentReport:
    """Totals of adaptive evaluation adjustments by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_adaptive_evaluation_adjustment_report(
    title: str,
    items: list[AdaptiveEvaluationAdjustment],
    clock: Clock,
) -> AdaptiveEvaluationAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveEvaluationAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_evaluation_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_evaluation_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
