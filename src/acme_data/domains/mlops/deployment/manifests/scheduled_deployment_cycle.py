"""Scheduled deployment cycles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledDeploymentCycleStatus(StrEnum):
    """Where a scheduled deployment cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledDeploymentCycle:
    """The record of a scheduled deployment cycle and its current status."""

    code: str
    title: str
    drift: float
    minimum: float
    duration_minutes: int
    category: str
    row_count: int
    contact_email: str
    score: float
    retries: int
    attempts: int
    status: ScheduledDeploymentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeploymentCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeploymentCycleStatus) -> bool:
        match self.status:
            case ScheduledDeploymentCycleStatus.REQUESTED:
                return next_ == ScheduledDeploymentCycleStatus.GRANTED
            case ScheduledDeploymentCycleStatus.GRANTED:
                match next_:
                    case ScheduledDeploymentCycleStatus.REVOKED | ScheduledDeploymentCycleStatus.EXPIRED:
                        return True
                return False
            case ScheduledDeploymentCycleStatus.REVOKED:
                return next_ == ScheduledDeploymentCycleStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledDeploymentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled deployment cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(self.minimum - float(self.row_count), 2)

    def copy(self) -> ScheduledDeploymentCycle:
        return ScheduledDeploymentCycle(
            code=self.code,
            title=self.title,
            drift=self.drift,
            minimum=self.minimum,
            duration_minutes=self.duration_minutes,
            category=self.category,
            row_count=self.row_count,
            contact_email=self.contact_email,
            score=self.score,
            retries=self.retries,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_deployment_cycle(code: str, title: str) -> ScheduledDeploymentCycle:
    """Starts a scheduled deployment cycle in status requested."""
    return ScheduledDeploymentCycle(
        code=code,
        title=title,
        drift=0.0,
        minimum=0.0,
        duration_minutes=0,
        category="",
        row_count=0,
        contact_email="",
        score=0.0,
        retries=0,
        attempts=0,
        status=ScheduledDeploymentCycleStatus.REQUESTED,
    )


class ScheduledDeploymentCycleRule(Protocol):
    """A rule a scheduled deployment cycle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDeploymentCycle) -> list[str]: ...


@dataclass
class ScheduledDeploymentCycleRequiredCategoryRule:
    message: str

    def check(self, item: ScheduledDeploymentCycle) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeploymentCycleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDeploymentCycle) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ScheduledDeploymentCycleCategoryLengthRule:
    max_length: int

    def check(self, item: ScheduledDeploymentCycle) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDeploymentCycleValidator:
    """Runs every rule of a scheduled deployment cycle."""

    rules: list[ScheduledDeploymentCycleRule]

    def validate(self, item: ScheduledDeploymentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDeploymentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDeploymentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_deployment_cycle_validator() -> ScheduledDeploymentCycleValidator:
    return ScheduledDeploymentCycleValidator(
        rules=[ScheduledDeploymentCycleRequiredCategoryRule(message="scheduled deployment cycle needs an entry"), ScheduledDeploymentCycleDurationMinutesRangeRule(min=255, max=255), ScheduledDeploymentCycleCategoryLengthRule(max_length=80)],
    )


class ScheduledDeploymentCycleModifier(Protocol):
    """One step of the scheduled deployment cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeploymentCycle, value: float) -> float: ...


@dataclass
class FlaggedScheduledDeploymentCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDeploymentCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledDeploymentCycleDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ScheduledDeploymentCycle, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class CategoryScheduledDeploymentCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ScheduledDeploymentCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumScheduledDeploymentCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledDeploymentCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledDeploymentCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDeploymentCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledDeploymentCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledDeploymentCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledDeploymentCycleEngine:
    """Runs the scheduled deployment cycle steps in order and keeps a trace of each."""

    steps: list[ScheduledDeploymentCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledDeploymentCycle) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledDeploymentCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_deployment_cycle_engine(flags: Registry) -> ScheduledDeploymentCycleEngine:
    return ScheduledDeploymentCycleEngine(
        steps=[FlaggedScheduledDeploymentCycleAdjuster(flags=flags, flag="scheduled-deployment-cycle-tiered", percent=-3.1), ScheduledDeploymentCycleDriftOffsetAdjuster(weight=1.13), CategoryScheduledDeploymentCycleAdjuster(factors={"retail": 1.31}), MinimumScheduledDeploymentCycleAdjuster(minimum=35.4), CapScheduledDeploymentCycleAdjuster(cap=18936.0), TieredScheduledDeploymentCycleAdjuster(bounds=[5087.0, 8437.0], rates=[0.81, 1.19])],
        trace=[],
        floor=3.0,
        ceiling=16740.2,
    )


@dataclass
class ScheduledDeploymentCycleView:
    """How screens and exports show a scheduled deployment cycle."""

    code_text: str
    title: str
    drift: str
    minimum: str
    duration_minutes: str
    category_text: str
    row_count: str
    contact_email: str
    score: str
    retries: str
    attempts_text: str
    status_label: str


def to_scheduled_deployment_cycle_view(item: ScheduledDeploymentCycle) -> ScheduledDeploymentCycleView:
    return ScheduledDeploymentCycleView(
        code_text=item.code,
        title=truncate(item.title, 120),
        drift=format(item.drift, ".2f"),
        minimum=format(item.minimum, ".2f"),
        duration_minutes=str(item.duration_minutes),
        category_text=item.category,
        row_count=str(item.row_count),
        contact_email=item.contact_email,
        score=format(item.score, ".2f"),
        retries=str(item.retries),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_deployment_cycle_views(
    items: list[ScheduledDeploymentCycle],
) -> list[ScheduledDeploymentCycleView]:
    views: list[ScheduledDeploymentCycleView] = []
    for item in items:
        views.append(to_scheduled_deployment_cycle_view(item))
    return views


def sum_scheduled_deployment_cycle_view(view: ScheduledDeploymentCycleView) -> float:
    parsed_drift = float(view.drift)
    parsed_minimum = float(view.minimum)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_drift + parsed_minimum + float(parsed_duration_minutes)


def scheduled_deployment_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83481.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83481.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_deployment_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_scheduled_deployment_cycle(score: float) -> str:
    """Names the band a scheduled deployment cycle score falls in."""
    if score < 18.7:
        return "high"
    if score < 20.8:
        return "medium"
    if score < 70.3:
        return "low"
    return "critical"
