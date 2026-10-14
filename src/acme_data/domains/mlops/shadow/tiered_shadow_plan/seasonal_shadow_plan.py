"""Seasonal shadow plans: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class SeasonalShadowPlanStatus(StrEnum):
    """Where a seasonal shadow plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalShadowPlan:
    """A seasonal shadow plan as the shadow team keeps it."""

    code: str
    label: str
    null_ratio: float
    phone: str
    accuracy: float
    description: str
    quantity: int
    channel: str
    drift: float
    amount: float
    status: SeasonalShadowPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalShadowPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalShadowPlanStatus) -> bool:
        match self.status:
            case SeasonalShadowPlanStatus.OPEN:
                return next_ == SeasonalShadowPlanStatus.RESOLVED or next_ == SeasonalShadowPlanStatus.REOPENED
            case SeasonalShadowPlanStatus.IN_REVIEW:
                return next_ == SeasonalShadowPlanStatus.ARCHIVED
            case SeasonalShadowPlanStatus.RESOLVED:
                match next_:
                    case SeasonalShadowPlanStatus.REOPENED | SeasonalShadowPlanStatus.ARCHIVED:
                        return True
                return False
            case SeasonalShadowPlanStatus.REOPENED:
                match next_:
                    case SeasonalShadowPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalShadowPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal shadow plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(float(self.quantity) - self.amount, 2)

    def copy(self) -> SeasonalShadowPlan:
        return SeasonalShadowPlan(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            phone=self.phone,
            accuracy=self.accuracy,
            description=self.description,
            quantity=self.quantity,
            channel=self.channel,
            drift=self.drift,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_shadow_plan(code: str, label: str) -> SeasonalShadowPlan:
    """Starts a seasonal shadow plan in status open."""
    return SeasonalShadowPlan(
        code=code,
        label=label,
        null_ratio=0.0,
        phone="",
        accuracy=0.0,
        description="",
        quantity=0,
        channel="",
        drift=0.0,
        amount=0.0,
        status=SeasonalShadowPlanStatus.OPEN,
    )


class SeasonalShadowPlanRule(Protocol):
    """A rule a seasonal shadow plan must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalShadowPlan) -> list[str]: ...


@dataclass
class SeasonalShadowPlanRequiredLabelRule:
    message: str

    def check(self, item: SeasonalShadowPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalShadowPlanAllowedChannelRule:
    allowed: list[str]

    def check(self, item: SeasonalShadowPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is duplicated"]
        return []


@dataclass
class SeasonalShadowPlanPhoneLengthRule:
    max_length: int

    def check(self, item: SeasonalShadowPlan) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalShadowPlanValidator:
    """Runs every rule of a seasonal shadow plan."""

    rules: list[SeasonalShadowPlanRule]

    def validate(self, item: SeasonalShadowPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalShadowPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalShadowPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_shadow_plan_validator() -> SeasonalShadowPlanValidator:
    return SeasonalShadowPlanValidator(
        rules=[SeasonalShadowPlanRequiredLabelRule(message="seasonal shadow plan needs this field"), SeasonalShadowPlanAllowedChannelRule(allowed=["default", "strict"]), SeasonalShadowPlanPhoneLengthRule(max_length=64)],
    )


class SeasonalShadowPlanStep(Protocol):
    """One step of the seasonal shadow plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalShadowPlan, value: float) -> float: ...


@dataclass
class FlaggedSeasonalShadowPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalShadowPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalShadowPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalShadowPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ChannelSeasonalShadowPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: SeasonalShadowPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSeasonalShadowPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalShadowPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalShadowPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalShadowPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalShadowPlanEngine:
    """Runs the seasonal shadow plan steps in order and keeps a trace of each."""

    steps: list[SeasonalShadowPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalShadowPlan) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[SeasonalShadowPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_shadow_plan_engine(flags: Registry) -> SeasonalShadowPlanEngine:
    return SeasonalShadowPlanEngine(
        steps=[FlaggedSeasonalShadowPlanAdjuster(flags=flags, flag="seasonal-shadow-plan-legacy", percent=-3.9), RoundingSeasonalShadowPlanAdjuster(step=0.05), ChannelSeasonalShadowPlanAdjuster(factors={"central": 1.22}), MinimumSeasonalShadowPlanAdjuster(minimum=38.7), PercentSeasonalShadowPlanAdjuster(percent=5.5)],
        trace=[],
        floor=2.9,
        ceiling=86470.7,
    )


def seasonal_shadow_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_shadow_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_seasonal_shadow_plan_code(code: str) -> str:
    """Puts a seasonal shadow plan code in its canonical SSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSP-"):
        return clean
    return f"SSP-{clean.replace(' ', '-')}"


def seasonal_shadow_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20172.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20172.0:
            break
        spent += amount
        accepted += 1
    return accepted
