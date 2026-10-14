"""Rolling variant exceptions: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingVariantExceptionStatus(StrEnum):
    """Where a rolling variant exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingVariantException:
    """A rolling variant exception as the variant team keeps it."""

    code: str
    label: str
    version: int
    phone: str
    limit: int
    ratio: float
    archived: bool
    status: RollingVariantExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingVariantExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingVariantExceptionStatus) -> bool:
        match self.status:
            case RollingVariantExceptionStatus.IDLE:
                match next_:
                    case RollingVariantExceptionStatus.DRAINING:
                        return True
                return False
            case RollingVariantExceptionStatus.WARMING:
                return next_ == RollingVariantExceptionStatus.READY or next_ == RollingVariantExceptionStatus.STOPPED
            case RollingVariantExceptionStatus.READY:
                match next_:
                    case RollingVariantExceptionStatus.DRAINING | RollingVariantExceptionStatus.STOPPED:
                        return True
                return False
            case RollingVariantExceptionStatus.DRAINING:
                return next_ == RollingVariantExceptionStatus.STOPPED
        return False

    def move_to(self, next_: RollingVariantExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling variant exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'rolling variant exception'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.limit) * self.ratio, 2)

    def copy(self) -> RollingVariantException:
        return RollingVariantException(
            code=self.code,
            label=self.label,
            version=self.version,
            phone=self.phone,
            limit=self.limit,
            ratio=self.ratio,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_variant_exception(code: str, label: str) -> RollingVariantException:
    """Starts a rolling variant exception in status idle."""
    return RollingVariantException(
        code=code,
        label=label,
        version=0,
        phone="",
        limit=0,
        ratio=0.0,
        archived=False,
        status=RollingVariantExceptionStatus.IDLE,
    )


class RollingVariantExceptionRule(Protocol):
    """A rule a rolling variant exception must pass. Check returns its problems, or none."""

    def check(self, item: RollingVariantException) -> list[str]: ...


@dataclass
class RollingVariantExceptionRequiredPhoneRule:
    message: str

    def check(self, item: RollingVariantException) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingVariantExceptionLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingVariantException) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RollingVariantExceptionPhoneLengthRule:
    max_length: int

    def check(self, item: RollingVariantException) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingVariantExceptionValidator:
    """Runs every rule of a rolling variant exception."""

    rules: list[RollingVariantExceptionRule]

    def validate(self, item: RollingVariantException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingVariantException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingVariantException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_variant_exception_validator() -> RollingVariantExceptionValidator:
    return RollingVariantExceptionValidator(
        rules=[RollingVariantExceptionRequiredPhoneRule(message="rolling variant exception needs a value"), RollingVariantExceptionLimitRangeRule(min=32, max=86400), RollingVariantExceptionPhoneLengthRule(max_length=86400)],
    )


class RollingVariantExceptionAdjuster(Protocol):
    """One step of the rolling variant exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingVariantException, value: float) -> float: ...


@dataclass
class CapRollingVariantExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingVariantException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingVariantExceptionRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: RollingVariantException, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class LabelRollingVariantExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingVariantException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollingVariantExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingVariantException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingVariantExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingVariantException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingVariantExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingVariantException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingVariantExceptionEngine:
    """Runs the rolling variant exception steps in order and keeps a trace of each."""

    steps: list[RollingVariantExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingVariantException) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[RollingVariantException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_variant_exception_engine(flags: Registry) -> RollingVariantExceptionEngine:
    return RollingVariantExceptionEngine(
        steps=[CapRollingVariantExceptionAdjuster(cap=18083.0), RollingVariantExceptionRatioOffsetAdjuster(weight=1.0), LabelRollingVariantExceptionAdjuster(factors={"south": 0.88, "central": 1.27, "online": 1.32}), FlaggedRollingVariantExceptionAdjuster(flags=flags, flag="rolling-variant-exception-tiered", percent=0.9), PercentRollingVariantExceptionAdjuster(percent=18.9), RoundingRollingVariantExceptionAdjuster(step=0.05)],
        trace=[],
        floor=4.9,
        ceiling=49470.1,
    )


def rolling_variant_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74363.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74363.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_variant_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_variant_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_variant_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-variant-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
