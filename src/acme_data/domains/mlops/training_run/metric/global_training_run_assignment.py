"""Global training run assignments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalTrainingRunAssignmentStatus(StrEnum):
    """Where a global training run assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalTrainingRunAssignment:
    """A global training run assignment as the training run team keeps it."""

    code: str
    name: str
    limit: int
    sequence: int
    discount: float
    expires_at: int
    status: GlobalTrainingRunAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTrainingRunAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalTrainingRunAssignmentStatus) -> bool:
        match self.status:
            case GlobalTrainingRunAssignmentStatus.NEW:
                return next_ == GlobalTrainingRunAssignmentStatus.QUEUED or next_ == GlobalTrainingRunAssignmentStatus.RUNNING
            case GlobalTrainingRunAssignmentStatus.QUEUED:
                return next_ == GlobalTrainingRunAssignmentStatus.RUNNING or next_ == GlobalTrainingRunAssignmentStatus.DONE
            case GlobalTrainingRunAssignmentStatus.RUNNING:
                return next_ == GlobalTrainingRunAssignmentStatus.FAILED
            case GlobalTrainingRunAssignmentStatus.DONE:
                return next_ == GlobalTrainingRunAssignmentStatus.FAILED
        return False

    def move_to(self, next_: GlobalTrainingRunAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global training run assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.expires_at) - float(self.sequence), 2)

    def copy(self) -> GlobalTrainingRunAssignment:
        return GlobalTrainingRunAssignment(
            code=self.code,
            name=self.name,
            limit=self.limit,
            sequence=self.sequence,
            discount=self.discount,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_training_run_assignment(code: str, name: str) -> GlobalTrainingRunAssignment:
    """Starts a global training run assignment in status new."""
    return GlobalTrainingRunAssignment(
        code=code,
        name=name,
        limit=0,
        sequence=0,
        discount=0.0,
        expires_at=0,
        status=GlobalTrainingRunAssignmentStatus.NEW,
    )


class GlobalTrainingRunAssignmentRule(Protocol):
    """A rule a global training run assignment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTrainingRunAssignment) -> list[str]: ...


@dataclass
class GlobalTrainingRunAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTrainingRunAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTrainingRunAssignmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalTrainingRunAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class GlobalTrainingRunAssignmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: GlobalTrainingRunAssignment) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class GlobalTrainingRunAssignmentRequiredNameRule:
    message: str

    def check(self, item: GlobalTrainingRunAssignment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTrainingRunAssignmentValidator:
    """Runs every rule of a global training run assignment."""

    rules: list[GlobalTrainingRunAssignmentRule]

    def validate(self, item: GlobalTrainingRunAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalTrainingRunAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTrainingRunAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_training_run_assignment_validator() -> GlobalTrainingRunAssignmentValidator:
    return GlobalTrainingRunAssignmentValidator(
        rules=[GlobalTrainingRunAssignmentCodePrefixRule(prefix="REF"), GlobalTrainingRunAssignmentAllowedNameRule(allowed=["seasonal"]), GlobalTrainingRunAssignmentLimitRangeRule(min=80, max=120), GlobalTrainingRunAssignmentRequiredNameRule(message="global training run assignment needs this field")],
    )


class GlobalTrainingRunAssignmentStep(Protocol):
    """One step of the global training run assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalTrainingRunAssignment, value: float) -> float: ...


@dataclass
class PercentGlobalTrainingRunAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalTrainingRunAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalTrainingRunAssignmentExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: GlobalTrainingRunAssignment, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class NameGlobalTrainingRunAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalTrainingRunAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGlobalTrainingRunAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalTrainingRunAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingGlobalTrainingRunAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalTrainingRunAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlobalTrainingRunAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalTrainingRunAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalTrainingRunAssignmentEngine:
    """Runs the global training run assignment steps in order and keeps a trace of each."""

    steps: list[GlobalTrainingRunAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalTrainingRunAssignment) -> float:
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

    def evaluate_all(self, items: list[GlobalTrainingRunAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_training_run_assignment_engine() -> GlobalTrainingRunAssignmentEngine:
    return GlobalTrainingRunAssignmentEngine(
        steps=[PercentGlobalTrainingRunAssignmentAdjuster(percent=12.3), GlobalTrainingRunAssignmentExpiresAtOffsetAdjuster(weight=0.16), NameGlobalTrainingRunAssignmentAdjuster(factors={"retail": 0.77, "online": 0.93}), CapGlobalTrainingRunAssignmentAdjuster(cap=27801.0), RoundingGlobalTrainingRunAssignmentAdjuster(step=0.05), TieredGlobalTrainingRunAssignmentAdjuster(bounds=[794.0, 1907.0, 2196.0, 7099.0], rates=[1.07, 0.88, 0.87, 0.92])],
        trace=[],
        floor=4.7,
        ceiling=51571.5,
    )


def global_training_run_assignment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_global_training_run_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-training-run-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
