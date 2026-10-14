"""Partition plan overrides: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class PartitionPlanOverrideStatus(StrEnum):
    """Where a partition plan override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PartitionPlanOverride:
    """One partition plan override, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    cost: float
    maximum: float
    ends_at: int
    window_days: int
    updated_at: int
    status: PartitionPlanOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanOverrideStatus) -> bool:
        match self.status:
            case PartitionPlanOverrideStatus.PLANNED:
                match next_:
                    case PartitionPlanOverrideStatus.SCHEDULED | PartitionPlanOverrideStatus.IN_PROGRESS:
                        return True
                return False
            case PartitionPlanOverrideStatus.SCHEDULED:
                match next_:
                    case PartitionPlanOverrideStatus.IN_PROGRESS | PartitionPlanOverrideStatus.COMPLETED:
                        return True
                return False
            case PartitionPlanOverrideStatus.IN_PROGRESS:
                return next_ == PartitionPlanOverrideStatus.COMPLETED or next_ == PartitionPlanOverrideStatus.CANCELLED
            case PartitionPlanOverrideStatus.COMPLETED:
                match next_:
                    case PartitionPlanOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(self.maximum + float(self.window_days), 2)

    def copy(self) -> PartitionPlanOverride:
        return PartitionPlanOverride(
            code=self.code,
            name=self.name,
            unit=self.unit,
            cost=self.cost,
            maximum=self.maximum,
            ends_at=self.ends_at,
            window_days=self.window_days,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_partition_plan_override(code: str, name: str) -> PartitionPlanOverride:
    """Starts a partition plan override in status planned."""
    return PartitionPlanOverride(
        code=code,
        name=name,
        unit="",
        cost=0.0,
        maximum=0.0,
        ends_at=0,
        window_days=0,
        updated_at=0,
        status=PartitionPlanOverrideStatus.PLANNED,
    )


class PartitionPlanOverrideRule(Protocol):
    """A rule a partition plan override must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanOverride) -> list[str]: ...


@dataclass
class PartitionPlanOverrideRequiredUnitRule:
    message: str

    def check(self, item: PartitionPlanOverride) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanOverrideNameLengthRule:
    max_length: int

    def check(self, item: PartitionPlanOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanOverrideCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanOverrideValidator:
    """Runs every rule of a partition plan override."""

    rules: list[PartitionPlanOverrideRule]

    def validate(self, item: PartitionPlanOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_override_validator() -> PartitionPlanOverrideValidator:
    return PartitionPlanOverrideValidator(
        rules=[PartitionPlanOverrideRequiredUnitRule(message="partition plan override needs this field"), PartitionPlanOverrideNameLengthRule(max_length=80), PartitionPlanOverrideCodePrefixRule(prefix="REF")],
    )


class PartitionPlanOverrideFactor(Protocol):
    """One step of the partition plan override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanOverride, value: float) -> float: ...


@dataclass
class UnitPartitionPlanOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PartitionPlanOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPartitionPlanOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPartitionPlanOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PartitionPlanOverrideUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: PartitionPlanOverride, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class FlaggedPartitionPlanOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanOverrideEngine:
    """Runs the partition plan override steps in order and keeps a trace of each."""

    steps: list[PartitionPlanOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PartitionPlanOverride) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[PartitionPlanOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_partition_plan_override_engine(flags: Registry) -> PartitionPlanOverrideEngine:
    return PartitionPlanOverrideEngine(
        steps=[UnitPartitionPlanOverrideAdjuster(factors={"south": 1.23, "north": 1.29, "online": 0.92}), CapPartitionPlanOverrideAdjuster(cap=35554.0), MinimumPartitionPlanOverrideAdjuster(minimum=26.6), PartitionPlanOverrideUpdatedAtOffsetAdjuster(weight=1.01), FlaggedPartitionPlanOverrideAdjuster(flags=flags, flag="partition-plan-override-manual", percent=-6.1)],
        trace=[],
        floor=1.2,
        ceiling=12691.7,
    )


def partition_plan_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def partition_plan_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def partition_plan_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28493.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28493.0:
            break
        spent += amount
        accepted += 1
    return accepted
