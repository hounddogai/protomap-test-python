"""Chargeback assignments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ChargebackAssignmentStatus(StrEnum):
    """Where a chargeback assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ChargebackAssignment:
    """A chargeback assignment. Its code is unique within a tenant."""

    code: str
    title: str
    created_at: int
    maximum: float
    budget: float
    threshold: float
    freshness_hours: int
    score: float
    category: str
    owner_team: str
    status: ChargebackAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ChargebackAssignmentStatus) -> bool:
        match self.status:
            case ChargebackAssignmentStatus.PLANNED:
                return next_ == ChargebackAssignmentStatus.IN_PROGRESS or next_ == ChargebackAssignmentStatus.COMPLETED
            case ChargebackAssignmentStatus.SCHEDULED:
                return next_ == ChargebackAssignmentStatus.IN_PROGRESS or next_ == ChargebackAssignmentStatus.CANCELLED
            case ChargebackAssignmentStatus.IN_PROGRESS:
                match next_:
                    case ChargebackAssignmentStatus.COMPLETED | ChargebackAssignmentStatus.CANCELLED:
                        return True
                return False
            case ChargebackAssignmentStatus.COMPLETED:
                return next_ == ChargebackAssignmentStatus.CANCELLED
        return False

    def move_to(self, next_: ChargebackAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'chargeback assignment'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.freshness_hours) + self.budget, 2)

    def copy(self) -> ChargebackAssignment:
        return ChargebackAssignment(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            maximum=self.maximum,
            budget=self.budget,
            threshold=self.threshold,
            freshness_hours=self.freshness_hours,
            score=self.score,
            category=self.category,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_chargeback_assignment(code: str, title: str) -> ChargebackAssignment:
    """Starts a chargeback assignment in status planned."""
    return ChargebackAssignment(
        code=code,
        title=title,
        created_at=0,
        maximum=0.0,
        budget=0.0,
        threshold=0.0,
        freshness_hours=0,
        score=0.0,
        category="",
        owner_team="",
        status=ChargebackAssignmentStatus.PLANNED,
    )


class ChargebackAssignmentRule(Protocol):
    """A rule a chargeback assignment must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackAssignment) -> list[str]: ...


@dataclass
class ChargebackAssignmentCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ChargebackAssignment) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackAssignmentTitleLengthRule:
    max_length: int

    def check(self, item: ChargebackAssignment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackAssignmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackAssignment) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ChargebackAssignmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ChargebackAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class ChargebackAssignmentBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackAssignment) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackAssignmentValidator:
    """Runs every rule of a chargeback assignment."""

    rules: list[ChargebackAssignmentRule]

    def validate(self, item: ChargebackAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_assignment_validator() -> ChargebackAssignmentValidator:
    return ChargebackAssignmentValidator(
        rules=[ChargebackAssignmentCreatedAtRangeRule(min=1000, max=86400), ChargebackAssignmentCodeLengthRule(max_length=16), ChargebackAssignmentTitleLengthRule(max_length=1000), ChargebackAssignmentThresholdRangeRule(min=9.7, max=4933.8), ChargebackAssignmentAllowedTitleRule(allowed=[]), ChargebackAssignmentBudgetRangeRule(min=10.0, max=1183.3)],
    )


class ChargebackAssignmentFactor(Protocol):
    """One step of the chargeback assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackAssignment, value: float) -> float: ...


@dataclass
class ChargebackAssignmentFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: ChargebackAssignment, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class FlaggedChargebackAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryChargebackAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ChargebackAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ChargebackAssignmentEngine:
    """Runs the chargeback assignment steps in order and keeps a trace of each."""

    steps: list[ChargebackAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ChargebackAssignment) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[ChargebackAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_chargeback_assignment_engine(flags: Registry) -> ChargebackAssignmentEngine:
    return ChargebackAssignmentEngine(
        steps=[ChargebackAssignmentFreshnessHoursOffsetAdjuster(weight=1.36), FlaggedChargebackAssignmentAdjuster(flags=flags, flag="chargeback-assignment-default", percent=-7.0), CategoryChargebackAssignmentAdjuster(factors={"south": 1.11})],
        trace=[],
        floor=0.5,
        ceiling=89946.5,
    )


@dataclass
class ChargebackAssignmentView:
    """How screens and exports show a chargeback assignment."""

    code_text: str
    title_text: str
    created_at: str
    maximum_text: str
    budget_text: str
    threshold: str
    freshness_hours_text: str
    score: str
    category: str
    owner_team: str
    status_label: str


def to_chargeback_assignment_view(item: ChargebackAssignment) -> ChargebackAssignmentView:
    return ChargebackAssignmentView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        created_at=str(item.created_at),
        maximum_text=format(item.maximum, ".2f"),
        budget_text=format(item.budget, ".2f"),
        threshold=format(item.threshold, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        score=format(item.score, ".2f"),
        category=item.category,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_assignment_views(items: list[ChargebackAssignment]) -> list[ChargebackAssignmentView]:
    views: list[ChargebackAssignmentView] = []
    for item in items:
        views.append(to_chargeback_assignment_view(item))
    return views


def sum_chargeback_assignment_view(view: ChargebackAssignmentView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_maximum = float(view.maximum_text)
    parsed_budget = float(view.budget_text)
    return float(parsed_created_at) + parsed_maximum + parsed_budget


def chargeback_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_chargeback_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def chargeback_assignment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
