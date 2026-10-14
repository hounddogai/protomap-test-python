"""Throttle adjustments: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ThrottleAdjustmentStatus(StrEnum):
    """Where a throttle adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ThrottleAdjustment:
    """A throttle adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    country: str
    null_ratio: float
    currency: str
    partition: str
    source: str
    maximum: float
    margin: float
    ratio: float
    status: ThrottleAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ThrottleAdjustmentStatus) -> bool:
        match self.status:
            case ThrottleAdjustmentStatus.IDLE:
                return next_ == ThrottleAdjustmentStatus.WARMING or next_ == ThrottleAdjustmentStatus.READY
            case ThrottleAdjustmentStatus.WARMING:
                match next_:
                    case ThrottleAdjustmentStatus.DRAINING | ThrottleAdjustmentStatus.STOPPED:
                        return True
                return False
            case ThrottleAdjustmentStatus.READY:
                match next_:
                    case ThrottleAdjustmentStatus.STOPPED:
                        return True
                return False
            case ThrottleAdjustmentStatus.DRAINING:
                return next_ == ThrottleAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: ThrottleAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(self.ratio + self.margin, 2)

    def copy(self) -> ThrottleAdjustment:
        return ThrottleAdjustment(
            code=self.code,
            name=self.name,
            phone=self.phone,
            country=self.country,
            null_ratio=self.null_ratio,
            currency=self.currency,
            partition=self.partition,
            source=self.source,
            maximum=self.maximum,
            margin=self.margin,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_throttle_adjustment(code: str, name: str) -> ThrottleAdjustment:
    """Starts a throttle adjustment in status idle."""
    return ThrottleAdjustment(
        code=code,
        name=name,
        phone="",
        country="",
        null_ratio=0.0,
        currency="",
        partition="",
        source="",
        maximum=0.0,
        margin=0.0,
        ratio=0.0,
        status=ThrottleAdjustmentStatus.IDLE,
    )


class ThrottleAdjustmentRule(Protocol):
    """A rule a throttle adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleAdjustment) -> list[str]: ...


@dataclass
class ThrottleAdjustmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleAdjustment) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ThrottleAdjustmentRequiredNameRule:
    message: str

    def check(self, item: ThrottleAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: ThrottleAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleAdjustmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: ThrottleAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class ThrottleAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleAdjustmentValidator:
    """Runs every rule of a throttle adjustment."""

    rules: list[ThrottleAdjustmentRule]

    def validate(self, item: ThrottleAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_adjustment_validator() -> ThrottleAdjustmentValidator:
    return ThrottleAdjustmentValidator(
        rules=[ThrottleAdjustmentMaximumRangeRule(min=8.3, max=993.8), ThrottleAdjustmentRequiredNameRule(message="throttle adjustment needs this field"), ThrottleAdjustmentRequiredCodeRule(message="throttle adjustment needs this field"), ThrottleAdjustmentAllowedNameRule(allowed=["capped"]), ThrottleAdjustmentCodeLengthRule(max_length=1000)],
    )


class ThrottleAdjustmentModifier(Protocol):
    """One step of the throttle adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleAdjustment, value: float) -> float: ...


@dataclass
class MinimumThrottleAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapThrottleAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredThrottleAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryThrottleAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ThrottleAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentThrottleAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingThrottleAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ThrottleAdjustmentEngine:
    """Runs the throttle adjustment steps in order and keeps a trace of each."""

    steps: list[ThrottleAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleAdjustment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_adjustment_engine() -> ThrottleAdjustmentEngine:
    return ThrottleAdjustmentEngine(
        steps=[MinimumThrottleAdjustmentAdjuster(minimum=24.0), CapThrottleAdjustmentAdjuster(cap=36285.0), TieredThrottleAdjustmentAdjuster(bounds=[8362.0, 8999.0, 9190.0], rates=[1.19, 0.89, 1.11]), CountryThrottleAdjustmentAdjuster(factors={"online": 1.03, "central": 1.02}), PercentThrottleAdjustmentAdjuster(percent=-1.8), RoundingThrottleAdjustmentAdjuster(step=1.0)],
        trace=[],
        floor=4.4,
        ceiling=66464.1,
    )


def throttle_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55838.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55838.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_throttle_adjustment(score: float) -> str:
    """Names the band a throttle adjustment score falls in."""
    if score < 8.7:
        return "ok"
    if score < 15.1:
        return "elevated"
    if score < 44.1:
        return "high"
    if score < 70.8:
        return "watch"
    return "medium"


def normalize_throttle_adjustment_code(code: str) -> str:
    """Puts a throttle adjustment code in its canonical TA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TA-"):
        return clean
    return f"TA-{clean.replace(' ', '-')}"
