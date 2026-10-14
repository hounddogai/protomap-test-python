"""Partition plan policies: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PartitionPlanPolicyStatus(StrEnum):
    """Where a partition plan policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PartitionPlanPolicy:
    """The record of a partition plan policy and its current status."""

    code: str
    name: str
    grace_days: int
    null_ratio: float
    attributes: dict[str, str]
    revision: int
    unit: str
    region: str
    status: PartitionPlanPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanPolicyStatus) -> bool:
        match self.status:
            case PartitionPlanPolicyStatus.OPEN:
                return next_ == PartitionPlanPolicyStatus.REOPENED
            case PartitionPlanPolicyStatus.IN_REVIEW:
                return next_ == PartitionPlanPolicyStatus.RESOLVED or next_ == PartitionPlanPolicyStatus.REOPENED
            case PartitionPlanPolicyStatus.RESOLVED:
                return next_ == PartitionPlanPolicyStatus.ARCHIVED
            case PartitionPlanPolicyStatus.REOPENED:
                return next_ == PartitionPlanPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: PartitionPlanPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.grace_days) - self.null_ratio, 2)

    def copy(self) -> PartitionPlanPolicy:
        return PartitionPlanPolicy(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            null_ratio=self.null_ratio,
            attributes=self.attributes,
            revision=self.revision,
            unit=self.unit,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_partition_plan_policy(code: str, name: str) -> PartitionPlanPolicy:
    """Starts a partition plan policy in status open."""
    return PartitionPlanPolicy(
        code=code,
        name=name,
        grace_days=0,
        null_ratio=0.0,
        attributes={},
        revision=0,
        unit="",
        region="",
        status=PartitionPlanPolicyStatus.OPEN,
    )


class PartitionPlanPolicyRule(Protocol):
    """A rule a partition plan policy must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanPolicy) -> list[str]: ...


@dataclass
class PartitionPlanPolicyRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanPolicy) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanPolicyUnitLengthRule:
    max_length: int

    def check(self, item: PartitionPlanPolicy) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanPolicyRequiredNameRule:
    message: str

    def check(self, item: PartitionPlanPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanPolicyGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanPolicy) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanPolicyValidator:
    """Runs every rule of a partition plan policy."""

    rules: list[PartitionPlanPolicyRule]

    def validate(self, item: PartitionPlanPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_policy_validator() -> PartitionPlanPolicyValidator:
    return PartitionPlanPolicyValidator(
        rules=[PartitionPlanPolicyRevisionRangeRule(min=120, max=3600), PartitionPlanPolicyUnitLengthRule(max_length=255), PartitionPlanPolicyRequiredNameRule(message="partition plan policy needs this field"), PartitionPlanPolicyGraceDaysRangeRule(min=80, max=86400)],
    )


class PartitionPlanPolicyFactor(Protocol):
    """One step of the partition plan policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanPolicy, value: float) -> float: ...


@dataclass
class UnitPartitionPlanPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PartitionPlanPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PartitionPlanPolicyNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: PartitionPlanPolicy, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class CapPartitionPlanPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPartitionPlanPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PartitionPlanPolicyEngine:
    """Runs the partition plan policy steps in order and keeps a trace of each."""

    steps: list[PartitionPlanPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PartitionPlanPolicy) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_partition_plan_policy_engine() -> PartitionPlanPolicyEngine:
    return PartitionPlanPolicyEngine(
        steps=[UnitPartitionPlanPolicyAdjuster(factors={"north": 1.04, "west": 0.93}), PartitionPlanPolicyNullRatioOffsetAdjuster(weight=0.32), CapPartitionPlanPolicyAdjuster(cap=36421.0), RoundingPartitionPlanPolicyAdjuster(step=0.25)],
        trace=[],
        floor=3.1,
        ceiling=83853.7,
    )


def probe_partition_plan_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_partition_plan_policy(score: float) -> str:
    """Names the band a partition plan policy score falls in."""
    if score < 21.3:
        return "ok"
    if score < 64.5:
        return "minimal"
    if score < 78.5:
        return "elevated"
    return "medium"


def partition_plan_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46690.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46690.0:
            break
        spent += amount
        accepted += 1
    return accepted
