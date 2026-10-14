"""Query plan milestones: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.baseline.dimension_baseline import (
    DimensionBaseline,
    classify_dimension_baseline,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class QueryPlanMilestoneStatus(StrEnum):
    """Where a query plan milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class QueryPlanMilestone:
    """One query plan milestone, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    name: str
    description: str
    channel: str
    contact_email: str
    owner_id: str
    drift: float
    freshness_hours: int
    status: QueryPlanMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanMilestoneStatus) -> bool:
        match self.status:
            case QueryPlanMilestoneStatus.PLANNED:
                match next_:
                    case QueryPlanMilestoneStatus.SCHEDULED | QueryPlanMilestoneStatus.IN_PROGRESS:
                        return True
                return False
            case QueryPlanMilestoneStatus.SCHEDULED:
                return next_ == QueryPlanMilestoneStatus.IN_PROGRESS or next_ == QueryPlanMilestoneStatus.COMPLETED
            case QueryPlanMilestoneStatus.IN_PROGRESS:
                match next_:
                    case QueryPlanMilestoneStatus.COMPLETED | QueryPlanMilestoneStatus.CANCELLED:
                        return True
                return False
            case QueryPlanMilestoneStatus.COMPLETED:
                return next_ == QueryPlanMilestoneStatus.CANCELLED
        return False

    def move_to(self, next_: QueryPlanMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'query plan milestone'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.freshness_hours) - self.drift, 2)

    def copy(self) -> QueryPlanMilestone:
        return QueryPlanMilestone(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            name=self.name,
            description=self.description,
            channel=self.channel,
            contact_email=self.contact_email,
            owner_id=self.owner_id,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_query_plan_milestone(code: str, title: str) -> QueryPlanMilestone:
    """Starts a query plan milestone in status planned."""
    return QueryPlanMilestone(
        code=code,
        title=title,
        dataset_id="",
        name="",
        description="",
        channel="",
        contact_email="",
        owner_id="",
        drift=0.0,
        freshness_hours=0,
        status=QueryPlanMilestoneStatus.PLANNED,
    )


class QueryPlanMilestoneRule(Protocol):
    """A rule a query plan milestone must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanMilestone) -> list[str]: ...


@dataclass
class QueryPlanMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: QueryPlanMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanMilestoneRequiredCodeRule:
    message: str

    def check(self, item: QueryPlanMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanMilestoneDatasetIdLengthRule:
    max_length: int

    def check(self, item: QueryPlanMilestone) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanMilestoneValidator:
    """Runs every rule of a query plan milestone."""

    rules: list[QueryPlanMilestoneRule]

    def validate(self, item: QueryPlanMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_milestone_validator() -> QueryPlanMilestoneValidator:
    return QueryPlanMilestoneValidator(
        rules=[QueryPlanMilestoneTitleLengthRule(max_length=1000), QueryPlanMilestoneRequiredCodeRule(message="query plan milestone needs an entry"), QueryPlanMilestoneDatasetIdLengthRule(max_length=32)],
    )


class QueryPlanMilestoneAdjuster(Protocol):
    """One step of the query plan milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanMilestone, value: float) -> float: ...


@dataclass
class CapQueryPlanMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingQueryPlanMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumQueryPlanMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryPlanMilestoneEngine:
    """Runs the query plan milestone steps in order and keeps a trace of each."""

    steps: list[QueryPlanMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryPlanMilestone) -> float:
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

    def evaluate_all(self, items: list[QueryPlanMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_plan_milestone_engine() -> QueryPlanMilestoneEngine:
    return QueryPlanMilestoneEngine(
        steps=[CapQueryPlanMilestoneAdjuster(cap=30867.0), RoundingQueryPlanMilestoneAdjuster(step=0.05), MinimumQueryPlanMilestoneAdjuster(minimum=40.4)],
        trace=[],
        floor=3.6,
        ceiling=49155.3,
    )


def probe_query_plan_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("query-plan-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_query_plan_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_query_plan_milestone_code(code: str) -> str:
    """Puts a query plan milestone code in its canonical QPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPM-"):
        return clean
    return f"QPM-{clean.replace(' ', '-')}"


def classify_query_plan_milestone(score: float) -> str:
    """Names the band a query plan milestone score falls in."""
    if score < 35.4:
        return "ok"
    if score < 60.8:
        return "elevated"
    if score < 77.0:
        return "critical"
    return "high"


def summarize_dimension_baselines_for_milestone(items: list[DimensionBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_query_plan_milestones_from_baseline(items: list[DimensionBaseline]) -> list[QueryPlanMilestone]:
    out: list[QueryPlanMilestone] = []
    for item in items:
        derived = new_query_plan_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_query_plan_milestone(item: QueryPlanMilestone) -> str:
    return classify_dimension_baseline(item.adjusted_total())
