"""Lenient query plan assignments: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientQueryPlanAssignmentStatus(StrEnum):
    """Where a lenient query plan assignment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientQueryPlanAssignment:
    """A lenient query plan assignment as the query plan team keeps it."""

    code: str
    title: str
    rate: float
    drift: float
    minimum: float
    revision: int
    version: int
    status: LenientQueryPlanAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQueryPlanAssignmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientQueryPlanAssignmentStatus) -> bool:
        match self.status:
            case LenientQueryPlanAssignmentStatus.PLANNED:
                match next_:
                    case LenientQueryPlanAssignmentStatus.SCHEDULED | LenientQueryPlanAssignmentStatus.COMPLETED:
                        return True
                return False
            case LenientQueryPlanAssignmentStatus.SCHEDULED:
                match next_:
                    case LenientQueryPlanAssignmentStatus.CANCELLED:
                        return True
                return False
            case LenientQueryPlanAssignmentStatus.IN_PROGRESS:
                match next_:
                    case LenientQueryPlanAssignmentStatus.CANCELLED:
                        return True
                return False
            case LenientQueryPlanAssignmentStatus.COMPLETED:
                match next_:
                    case LenientQueryPlanAssignmentStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientQueryPlanAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient query plan assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(self.rate * self.drift, 2)

    def copy(self) -> LenientQueryPlanAssignment:
        return LenientQueryPlanAssignment(
            code=self.code,
            title=self.title,
            rate=self.rate,
            drift=self.drift,
            minimum=self.minimum,
            revision=self.revision,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_query_plan_assignment(code: str, title: str) -> LenientQueryPlanAssignment:
    """Starts a lenient query plan assignment in status planned."""
    return LenientQueryPlanAssignment(
        code=code,
        title=title,
        rate=0.0,
        drift=0.0,
        minimum=0.0,
        revision=0,
        version=0,
        status=LenientQueryPlanAssignmentStatus.PLANNED,
    )


class LenientQueryPlanAssignmentRule(Protocol):
    """A rule a lenient query plan assignment must pass. Check returns its problems, or none."""

    def check(self, item: LenientQueryPlanAssignment) -> list[str]: ...


@dataclass
class LenientQueryPlanAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: LenientQueryPlanAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientQueryPlanAssignmentMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LenientQueryPlanAssignment) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientQueryPlanAssignmentRequiredCodeRule:
    message: str

    def check(self, item: LenientQueryPlanAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientQueryPlanAssignmentValidator:
    """Runs every rule of a lenient query plan assignment."""

    rules: list[LenientQueryPlanAssignmentRule]

    def validate(self, item: LenientQueryPlanAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientQueryPlanAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientQueryPlanAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_query_plan_assignment_validator() -> LenientQueryPlanAssignmentValidator:
    return LenientQueryPlanAssignmentValidator(
        rules=[LenientQueryPlanAssignmentCodeLengthRule(max_length=255), LenientQueryPlanAssignmentMinimumRangeRule(min=7.5, max=2514.3), LenientQueryPlanAssignmentRequiredCodeRule(message="lenient query plan assignment needs this field")],
    )


class LenientQueryPlanAssignmentAdjuster(Protocol):
    """One step of the lenient query plan assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientQueryPlanAssignment, value: float) -> float: ...


@dataclass
class LenientQueryPlanAssignmentDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: LenientQueryPlanAssignment, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PercentLenientQueryPlanAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientQueryPlanAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientQueryPlanAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientQueryPlanAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientQueryPlanAssignmentEngine:
    """Runs the lenient query plan assignment steps in order and keeps a trace of each."""

    steps: list[LenientQueryPlanAssignmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientQueryPlanAssignment) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientQueryPlanAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_query_plan_assignment_engine() -> LenientQueryPlanAssignmentEngine:
    return LenientQueryPlanAssignmentEngine(
        steps=[LenientQueryPlanAssignmentDriftOffsetAdjuster(weight=0.52), PercentLenientQueryPlanAssignmentAdjuster(percent=-11.6), RoundingLenientQueryPlanAssignmentAdjuster(step=0.25)],
        trace=[],
        floor=4.7,
        ceiling=99098.4,
    )


@dataclass
class LenientQueryPlanAssignmentReport:
    """Totals of lenient query plan assignments by title."""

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


def build_lenient_query_plan_assignment_report(
    title: str,
    items: list[LenientQueryPlanAssignment],
    clock: Clock,
) -> LenientQueryPlanAssignmentReport:
    groups: dict[str, list[LenientQueryPlanAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientQueryPlanAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return LenientQueryPlanAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_lenient_query_plan_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-query-plan-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_query_plan_assignment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_lenient_query_plan_assignment(score: float) -> str:
    """Names the band a lenient query plan assignment score falls in."""
    if score < 44.2:
        return "high"
    if score < 56.3:
        return "elevated"
    return "minimal"
