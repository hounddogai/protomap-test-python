"""Tiered analysis assignments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredAnalysisAssignmentStatus(StrEnum):
    """Where a tiered analysis assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredAnalysisAssignment:
    """A tiered analysis assignment. Its code is unique within a tenant."""

    code: str
    name: str
    partition: str
    score: float
    floor_value: float
    status: TieredAnalysisAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAnalysisAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredAnalysisAssignmentStatus) -> bool:
        match self.status:
            case TieredAnalysisAssignmentStatus.PROPOSED:
                return next_ == TieredAnalysisAssignmentStatus.APPROVED or next_ == TieredAnalysisAssignmentStatus.WITHDRAWN
            case TieredAnalysisAssignmentStatus.APPROVED:
                match next_:
                    case TieredAnalysisAssignmentStatus.WITHDRAWN:
                        return True
                return False
            case TieredAnalysisAssignmentStatus.REJECTED:
                return next_ == TieredAnalysisAssignmentStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredAnalysisAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered analysis assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered analysis assignment'} {self.code}"

    def effective_load(self) -> float:
        return round(self.floor_value * self.score, 2)

    def copy(self) -> TieredAnalysisAssignment:
        return TieredAnalysisAssignment(
            code=self.code,
            name=self.name,
            partition=self.partition,
            score=self.score,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_analysis_assignment(code: str, name: str) -> TieredAnalysisAssignment:
    """Starts a tiered analysis assignment in status proposed."""
    return TieredAnalysisAssignment(
        code=code,
        name=name,
        partition="",
        score=0.0,
        floor_value=0.0,
        status=TieredAnalysisAssignmentStatus.PROPOSED,
    )


class TieredAnalysisAssignmentRule(Protocol):
    """A rule a tiered analysis assignment must pass. Check returns its problems, or none."""

    def check(self, item: TieredAnalysisAssignment) -> list[str]: ...


@dataclass
class TieredAnalysisAssignmentNameLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisAssignmentPartitionLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisAssignment) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisAssignmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: TieredAnalysisAssignment) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class TieredAnalysisAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisAssignmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredAnalysisAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class TieredAnalysisAssignmentValidator:
    """Runs every rule of a tiered analysis assignment."""

    rules: list[TieredAnalysisAssignmentRule]

    def validate(self, item: TieredAnalysisAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredAnalysisAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAnalysisAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_analysis_assignment_validator() -> TieredAnalysisAssignmentValidator:
    return TieredAnalysisAssignmentValidator(
        rules=[TieredAnalysisAssignmentNameLengthRule(max_length=120), TieredAnalysisAssignmentPartitionLengthRule(max_length=120), TieredAnalysisAssignmentScoreRangeRule(min=3.7, max=3068.6), TieredAnalysisAssignmentCodeLengthRule(max_length=1000), TieredAnalysisAssignmentAllowedCodeRule(allowed=[])],
    )


class TieredAnalysisAssignmentAdjuster(Protocol):
    """One step of the tiered analysis assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredAnalysisAssignment, value: float) -> float: ...


@dataclass
class MinimumTieredAnalysisAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredAnalysisAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredAnalysisAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredAnalysisAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameTieredAnalysisAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TieredAnalysisAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAnalysisAssignmentEngine:
    """Runs the tiered analysis assignment steps in order and keeps a trace of each."""

    steps: list[TieredAnalysisAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredAnalysisAssignment) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[TieredAnalysisAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_analysis_assignment_engine() -> TieredAnalysisAssignmentEngine:
    return TieredAnalysisAssignmentEngine(
        steps=[MinimumTieredAnalysisAssignmentAdjuster(minimum=4.8), TieredTieredAnalysisAssignmentAdjuster(bounds=[917.0, 7626.0, 9445.0], rates=[1.01, 1.03, 0.8]), NameTieredAnalysisAssignmentAdjuster(factors={"east": 0.81, "north": 1.07})],
        trace=[],
        floor=4.8,
        ceiling=89751.3,
    )


@dataclass
class TieredAnalysisAssignmentView:
    """How screens and exports show a tiered analysis assignment."""

    code: str
    name_text: str
    partition: str
    score: str
    floor_value: str
    status_label: str


def to_tiered_analysis_assignment_view(item: TieredAnalysisAssignment) -> TieredAnalysisAssignmentView:
    return TieredAnalysisAssignmentView(
        code=item.code,
        name_text=truncate(item.name, 120),
        partition=item.partition,
        score=format(item.score, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_analysis_assignment_views(
    items: list[TieredAnalysisAssignment],
) -> list[TieredAnalysisAssignmentView]:
    views: list[TieredAnalysisAssignmentView] = []
    for item in items:
        views.append(to_tiered_analysis_assignment_view(item))
    return views


def sum_tiered_analysis_assignment_view(view: TieredAnalysisAssignmentView) -> float:
    parsed_score = float(view.score)
    parsed_floor_value = float(view.floor_value)
    return parsed_score + parsed_floor_value


def tiered_analysis_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_tiered_analysis_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-analysis-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_analysis_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78691.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78691.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_analysis_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
