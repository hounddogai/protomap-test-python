"""Global view plans: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_schedule.tiered_cache_entry_schedule import (
    TieredCacheEntrySchedule,
    classify_tiered_cache_entry_schedule,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalViewPlanStatus(StrEnum):
    """Where a global view plan is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalViewPlan:
    """A global view plan as the view team keeps it."""

    code: str
    name: str
    active: bool
    window_days: int
    approved: bool
    partition: str
    sequence: int
    status: GlobalViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalViewPlanStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalViewPlanStatus) -> bool:
        match self.status:
            case GlobalViewPlanStatus.CREATED:
                match next_:
                    case GlobalViewPlanStatus.VALIDATED | GlobalViewPlanStatus.RETIRED:
                        return True
                return False
            case GlobalViewPlanStatus.VALIDATED:
                match next_:
                    case GlobalViewPlanStatus.RETIRED:
                        return True
                return False
            case GlobalViewPlanStatus.PUBLISHED:
                return next_ == GlobalViewPlanStatus.RETIRED
        return False

    def move_to(self, next_: GlobalViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.sequence) - float(self.window_days), 2)

    def copy(self) -> GlobalViewPlan:
        return GlobalViewPlan(
            code=self.code,
            name=self.name,
            active=self.active,
            window_days=self.window_days,
            approved=self.approved,
            partition=self.partition,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_view_plan(code: str, name: str) -> GlobalViewPlan:
    """Starts a global view plan in status created."""
    return GlobalViewPlan(
        code=code,
        name=name,
        active=False,
        window_days=0,
        approved=False,
        partition="",
        sequence=0,
        status=GlobalViewPlanStatus.CREATED,
    )


class GlobalViewPlanRule(Protocol):
    """A rule a global view plan must pass. Check returns its problems, or none."""

    def check(self, item: GlobalViewPlan) -> list[str]: ...


@dataclass
class GlobalViewPlanNameLengthRule:
    max_length: int

    def check(self, item: GlobalViewPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalViewPlanSequenceRangeRule:
    min: int
    max: int

    def check(self, item: GlobalViewPlan) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class GlobalViewPlanPartitionLengthRule:
    max_length: int

    def check(self, item: GlobalViewPlan) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalViewPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalViewPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class GlobalViewPlanValidator:
    """Runs every rule of a global view plan."""

    rules: list[GlobalViewPlanRule]

    def validate(self, item: GlobalViewPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalViewPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalViewPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_view_plan_validator() -> GlobalViewPlanValidator:
    return GlobalViewPlanValidator(
        rules=[GlobalViewPlanNameLengthRule(max_length=16), GlobalViewPlanSequenceRangeRule(min=120, max=255), GlobalViewPlanPartitionLengthRule(max_length=255), GlobalViewPlanAllowedCodeRule(allowed=["global", "scheduled"])],
    )


class GlobalViewPlanStep(Protocol):
    """One step of the global view plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalViewPlan, value: float) -> float: ...


@dataclass
class RoundingGlobalViewPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalViewPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGlobalViewPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalViewPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalViewPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalViewPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalViewPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalViewPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalViewPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalViewPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameGlobalViewPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalViewPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalViewPlanEngine:
    """Runs the global view plan steps in order and keeps a trace of each."""

    steps: list[GlobalViewPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalViewPlan) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalViewPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_view_plan_engine(flags: Registry) -> GlobalViewPlanEngine:
    return GlobalViewPlanEngine(
        steps=[RoundingGlobalViewPlanAdjuster(step=5.0), FlaggedGlobalViewPlanAdjuster(flags=flags, flag="global-view-plan-rolling", percent=-9.2), MinimumGlobalViewPlanAdjuster(minimum=29.1), PercentGlobalViewPlanAdjuster(percent=12.1), TieredGlobalViewPlanAdjuster(bounds=[687.0, 2799.0, 6511.0, 9533.0], rates=[0.93, 0.99, 1.07, 0.99]), NameGlobalViewPlanAdjuster(factors={"central": 0.86})],
        trace=[],
        floor=1.0,
        ceiling=94199.1,
    )


def global_view_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_global_view_plan_code(code: str) -> str:
    """Puts a global view plan code in its canonical GVP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GVP-"):
        return clean
    return f"GVP-{clean.replace(' ', '-')}"


def summarize_tiered_cache_entry_schedules_for_plan(items: list[TieredCacheEntrySchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_global_view_plans_from_schedule(items: list[TieredCacheEntrySchedule]) -> list[GlobalViewPlan]:
    out: list[GlobalViewPlan] = []
    for item in items:
        derived = new_global_view_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_global_view_plan(item: GlobalViewPlan) -> str:
    return classify_tiered_cache_entry_schedule(item.effective_exposure())
