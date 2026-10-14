"""Capped cursor plans: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class CappedCursorPlanStatus(StrEnum):
    """Where a capped cursor plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedCursorPlan:
    """A capped cursor plan as the cursor team keeps it."""

    code: str
    label: str
    approved: bool
    active: bool
    budget: float
    unit: str
    status: CappedCursorPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCursorPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedCursorPlanStatus) -> bool:
        match self.status:
            case CappedCursorPlanStatus.NEW:
                match next_:
                    case CappedCursorPlanStatus.RUNNING:
                        return True
                return False
            case CappedCursorPlanStatus.QUEUED:
                return next_ == CappedCursorPlanStatus.RUNNING or next_ == CappedCursorPlanStatus.FAILED
            case CappedCursorPlanStatus.RUNNING:
                match next_:
                    case CappedCursorPlanStatus.DONE:
                        return True
                return False
            case CappedCursorPlanStatus.DONE:
                return next_ == CappedCursorPlanStatus.FAILED
        return False

    def move_to(self, next_: CappedCursorPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cursor plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped cursor plan'} {self.code}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> CappedCursorPlan:
        return CappedCursorPlan(
            code=self.code,
            label=self.label,
            approved=self.approved,
            active=self.active,
            budget=self.budget,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_cursor_plan(code: str, label: str) -> CappedCursorPlan:
    """Starts a capped cursor plan in status new."""
    return CappedCursorPlan(
        code=code,
        label=label,
        approved=False,
        active=False,
        budget=0.0,
        unit="",
        status=CappedCursorPlanStatus.NEW,
    )


class CappedCursorPlanRule(Protocol):
    """A rule a capped cursor plan must pass. Check returns its problems, or none."""

    def check(self, item: CappedCursorPlan) -> list[str]: ...


@dataclass
class CappedCursorPlanBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CappedCursorPlan) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class CappedCursorPlanApprovedGuardRule:
    limit: float

    def check(self, item: CappedCursorPlan) -> list[str]:
        if item.approved and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while approved"]
        return []


@dataclass
class CappedCursorPlanRequiredUnitRule:
    message: str

    def check(self, item: CappedCursorPlan) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorPlanRequiredLabelRule:
    message: str

    def check(self, item: CappedCursorPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorPlanCodePrefixRule:
    prefix: str

    def check(self, item: CappedCursorPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCursorPlanRequiredCodeRule:
    message: str

    def check(self, item: CappedCursorPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorPlanValidator:
    """Runs every rule of a capped cursor plan."""

    rules: list[CappedCursorPlanRule]

    def validate(self, item: CappedCursorPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCursorPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCursorPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cursor_plan_validator() -> CappedCursorPlanValidator:
    return CappedCursorPlanValidator(
        rules=[CappedCursorPlanBudgetRangeRule(min=5.7, max=2374.9), CappedCursorPlanApprovedGuardRule(limit=2.9), CappedCursorPlanRequiredUnitRule(message="capped cursor plan needs a value"), CappedCursorPlanRequiredLabelRule(message="capped cursor plan needs an entry"), CappedCursorPlanCodePrefixRule(prefix="Q"), CappedCursorPlanRequiredCodeRule(message="capped cursor plan needs an entry")],
    )


class CappedCursorPlanModifier(Protocol):
    """One step of the capped cursor plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCursorPlan, value: float) -> float: ...


@dataclass
class PercentCappedCursorPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCursorPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedCursorPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCursorPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedCursorPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCursorPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedCursorPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCursorPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedCursorPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCursorPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class UnitCappedCursorPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: CappedCursorPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedCursorPlanEngine:
    """Runs the capped cursor plan steps in order and keeps a trace of each."""

    steps: list[CappedCursorPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedCursorPlan) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCursorPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_cursor_plan_engine(flags: Registry) -> CappedCursorPlanEngine:
    return CappedCursorPlanEngine(
        steps=[PercentCappedCursorPlanAdjuster(percent=20.4), RoundingCappedCursorPlanAdjuster(step=0.1), CapCappedCursorPlanAdjuster(cap=40213.0), FlaggedCappedCursorPlanAdjuster(flags=flags, flag="capped-cursor-plan-pending", percent=6.3), MinimumCappedCursorPlanAdjuster(minimum=35.9), UnitCappedCursorPlanAdjuster(factors={"west": 0.9, "east": 1.23, "retail": 1.08})],
        trace=[],
        floor=0.5,
        ceiling=3331.8,
    )


def capped_cursor_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_cursor_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38180.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38180.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_cursor_plan(score: float) -> str:
    """Names the band a capped cursor plan score falls in."""
    if score < 23.4:
        return "elevated"
    if score < 43.0:
        return "low"
    return "high"
