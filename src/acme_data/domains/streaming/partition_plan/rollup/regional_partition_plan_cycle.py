"""Regional partition plan cycles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalPartitionPlanCycleStatus(StrEnum):
    """Where a regional partition plan cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalPartitionPlanCycle:
    """One regional partition plan cycle, with what the planners need to act on it."""

    code: str
    label: str
    visible: bool
    weight: float
    attempts: int
    batch_size: int
    ratio: float
    phone: str
    description: str
    owner_id: str
    status: RegionalPartitionPlanCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalPartitionPlanCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalPartitionPlanCycleStatus) -> bool:
        match self.status:
            case RegionalPartitionPlanCycleStatus.IDLE:
                return next_ == RegionalPartitionPlanCycleStatus.WARMING or next_ == RegionalPartitionPlanCycleStatus.STOPPED
            case RegionalPartitionPlanCycleStatus.WARMING:
                return next_ == RegionalPartitionPlanCycleStatus.STOPPED
            case RegionalPartitionPlanCycleStatus.READY:
                return next_ == RegionalPartitionPlanCycleStatus.DRAINING or next_ == RegionalPartitionPlanCycleStatus.STOPPED
            case RegionalPartitionPlanCycleStatus.DRAINING:
                return next_ == RegionalPartitionPlanCycleStatus.STOPPED
        return False

    def move_to(self, next_: RegionalPartitionPlanCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional partition plan cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_total(self) -> float:
        return round(float(self.batch_size) + self.weight, 2)

    def copy(self) -> RegionalPartitionPlanCycle:
        return RegionalPartitionPlanCycle(
            code=self.code,
            label=self.label,
            visible=self.visible,
            weight=self.weight,
            attempts=self.attempts,
            batch_size=self.batch_size,
            ratio=self.ratio,
            phone=self.phone,
            description=self.description,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_partition_plan_cycle(code: str, label: str) -> RegionalPartitionPlanCycle:
    """Starts a regional partition plan cycle in status idle."""
    return RegionalPartitionPlanCycle(
        code=code,
        label=label,
        visible=False,
        weight=0.0,
        attempts=0,
        batch_size=0,
        ratio=0.0,
        phone="",
        description="",
        owner_id="",
        status=RegionalPartitionPlanCycleStatus.IDLE,
    )


class RegionalPartitionPlanCycleRule(Protocol):
    """A rule a regional partition plan cycle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalPartitionPlanCycle) -> list[str]: ...


@dataclass
class RegionalPartitionPlanCycleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalPartitionPlanCycle) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RegionalPartitionPlanCycleRatioRangeRule:
    min: float
    max: float

    def check(self, item: RegionalPartitionPlanCycle) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class RegionalPartitionPlanCycleAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: RegionalPartitionPlanCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is inconsistent"]
        return []


@dataclass
class RegionalPartitionPlanCycleRequiredDescriptionRule:
    message: str

    def check(self, item: RegionalPartitionPlanCycle) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalPartitionPlanCycleDescriptionLengthRule:
    max_length: int

    def check(self, item: RegionalPartitionPlanCycle) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalPartitionPlanCycleValidator:
    """Runs every rule of a regional partition plan cycle."""

    rules: list[RegionalPartitionPlanCycleRule]

    def validate(self, item: RegionalPartitionPlanCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalPartitionPlanCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalPartitionPlanCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_partition_plan_cycle_validator() -> RegionalPartitionPlanCycleValidator:
    return RegionalPartitionPlanCycleValidator(
        rules=[RegionalPartitionPlanCycleAttemptsRangeRule(min=16, max=86400), RegionalPartitionPlanCycleRatioRangeRule(min=3.8, max=4580.2), RegionalPartitionPlanCycleAllowedOwnerIdRule(allowed=["fallback", "strict", "seasonal"]), RegionalPartitionPlanCycleRequiredDescriptionRule(message="regional partition plan cycle needs a value"), RegionalPartitionPlanCycleDescriptionLengthRule(max_length=1000)],
    )


class RegionalPartitionPlanCycleModifier(Protocol):
    """One step of the regional partition plan cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalPartitionPlanCycle, value: float) -> float: ...


@dataclass
class RoundingRegionalPartitionPlanCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalPartitionPlanCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelRegionalPartitionPlanCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalPartitionPlanCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalPartitionPlanCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalPartitionPlanCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalPartitionPlanCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalPartitionPlanCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalPartitionPlanCycleEngine:
    """Runs the regional partition plan cycle steps in order and keeps a trace of each."""

    steps: list[RegionalPartitionPlanCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalPartitionPlanCycle) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalPartitionPlanCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_partition_plan_cycle_engine() -> RegionalPartitionPlanCycleEngine:
    return RegionalPartitionPlanCycleEngine(
        steps=[RoundingRegionalPartitionPlanCycleAdjuster(step=0.5), LabelRegionalPartitionPlanCycleAdjuster(factors={"south": 1.27}), CapRegionalPartitionPlanCycleAdjuster(cap=43134.0), TieredRegionalPartitionPlanCycleAdjuster(bounds=[3021.0, 3255.0, 7315.0], rates=[0.94, 0.93, 0.99])],
        trace=[],
        floor=3.9,
        ceiling=28278.2,
    )


def merge_regional_partition_plan_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_partition_plan_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22007.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22007.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_partition_plan_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_regional_partition_plan_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-partition-plan-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
