"""Consumer lag milestones: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.milestone.partition_plan_request import (
    PartitionPlanRequest,
    normalize_partition_plan_request_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConsumerLagMilestoneStatus(StrEnum):
    """Where a consumer lag milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsumerLagMilestone:
    """A consumer lag milestone as the consumer lag team keeps it."""

    code: str
    title: str
    category: str
    source: str
    schema_version: int
    status: ConsumerLagMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagMilestoneStatus) -> bool:
        match self.status:
            case ConsumerLagMilestoneStatus.PLANNED:
                match next_:
                    case ConsumerLagMilestoneStatus.SCHEDULED:
                        return True
                return False
            case ConsumerLagMilestoneStatus.SCHEDULED:
                match next_:
                    case ConsumerLagMilestoneStatus.COMPLETED | ConsumerLagMilestoneStatus.CANCELLED:
                        return True
                return False
            case ConsumerLagMilestoneStatus.IN_PROGRESS:
                match next_:
                    case ConsumerLagMilestoneStatus.COMPLETED | ConsumerLagMilestoneStatus.CANCELLED:
                        return True
                return False
            case ConsumerLagMilestoneStatus.COMPLETED:
                match next_:
                    case ConsumerLagMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> ConsumerLagMilestone:
        return ConsumerLagMilestone(
            code=self.code,
            title=self.title,
            category=self.category,
            source=self.source,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consumer_lag_milestone(code: str, title: str) -> ConsumerLagMilestone:
    """Starts a consumer lag milestone in status planned."""
    return ConsumerLagMilestone(
        code=code,
        title=title,
        category="",
        source="",
        schema_version=0,
        status=ConsumerLagMilestoneStatus.PLANNED,
    )


class ConsumerLagMilestoneRule(Protocol):
    """A rule a consumer lag milestone must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagMilestone) -> list[str]: ...


@dataclass
class ConsumerLagMilestoneSourceLengthRule:
    max_length: int

    def check(self, item: ConsumerLagMilestone) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagMilestoneRequiredCategoryRule:
    message: str

    def check(self, item: ConsumerLagMilestone) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagMilestoneCategoryLengthRule:
    max_length: int

    def check(self, item: ConsumerLagMilestone) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsumerLagMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ConsumerLagMilestoneValidator:
    """Runs every rule of a consumer lag milestone."""

    rules: list[ConsumerLagMilestoneRule]

    def validate(self, item: ConsumerLagMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_milestone_validator() -> ConsumerLagMilestoneValidator:
    return ConsumerLagMilestoneValidator(
        rules=[ConsumerLagMilestoneSourceLengthRule(max_length=16), ConsumerLagMilestoneTitleLengthRule(max_length=32), ConsumerLagMilestoneRequiredCategoryRule(message="consumer lag milestone needs this field"), ConsumerLagMilestoneRequiredCodeRule(message="consumer lag milestone needs an entry"), ConsumerLagMilestoneCategoryLengthRule(max_length=255), ConsumerLagMilestoneAllowedCodeRule(allowed=["lenient", "fallback", "rolling"])],
    )


class ConsumerLagMilestoneFactor(Protocol):
    """One step of the consumer lag milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagMilestone, value: float) -> float: ...


@dataclass
class CapConsumerLagMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredConsumerLagMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentConsumerLagMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryConsumerLagMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ConsumerLagMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsumerLagMilestoneSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: ConsumerLagMilestone, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class ConsumerLagMilestoneEngine:
    """Runs the consumer lag milestone steps in order and keeps a trace of each."""

    steps: list[ConsumerLagMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ConsumerLagMilestone) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ConsumerLagMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_consumer_lag_milestone_engine() -> ConsumerLagMilestoneEngine:
    return ConsumerLagMilestoneEngine(
        steps=[CapConsumerLagMilestoneAdjuster(cap=13096.0), TieredConsumerLagMilestoneAdjuster(bounds=[2170.0, 7757.0, 8390.0], rates=[0.93, 0.93, 1.2]), PercentConsumerLagMilestoneAdjuster(percent=-14.8), CategoryConsumerLagMilestoneAdjuster(factors={"east": 0.95, "central": 1.12, "online": 0.86}), ConsumerLagMilestoneSchemaVersionOffsetAdjuster(weight=0.65)],
        trace=[],
        floor=4.5,
        ceiling=23011.1,
    )


@dataclass
class ConsumerLagMilestoneView:
    """How screens and exports show a consumer lag milestone."""

    code: str
    title: str
    category: str
    source: str
    schema_version: str
    status_label: str


def to_consumer_lag_milestone_view(item: ConsumerLagMilestone) -> ConsumerLagMilestoneView:
    return ConsumerLagMilestoneView(
        code=item.code,
        title=item.title,
        category=item.category,
        source=item.source,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_milestone_views(items: list[ConsumerLagMilestone]) -> list[ConsumerLagMilestoneView]:
    views: list[ConsumerLagMilestoneView] = []
    for item in items:
        views.append(to_consumer_lag_milestone_view(item))
    return views


def sum_consumer_lag_milestone_view(view: ConsumerLagMilestoneView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


def probe_consumer_lag_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_consumer_lag_milestone(score: float) -> str:
    """Names the band a consumer lag milestone score falls in."""
    if score < 30.4:
        return "critical"
    if score < 48.8:
        return "low"
    if score < 62.5:
        return "elevated"
    if score < 93.5:
        return "minimal"
    return "ok"


def merge_consumer_lag_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consumer_lag_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_partition_plan_requests_for_milestone(items: list[PartitionPlanRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_consumer_lag_milestones_from_request(items: list[PartitionPlanRequest]) -> list[ConsumerLagMilestone]:
    out: list[ConsumerLagMilestone] = []
    for item in items:
        derived = new_consumer_lag_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_consumer_lag_milestone(item: ConsumerLagMilestone) -> str:
    return normalize_partition_plan_request_code(item.code)
