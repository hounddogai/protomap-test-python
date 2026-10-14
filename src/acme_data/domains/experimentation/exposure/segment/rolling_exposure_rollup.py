"""Rolling exposure rollups: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingExposureRollupStatus(StrEnum):
    """Where a rolling exposure rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingExposureRollup:
    """A rolling exposure rollup as the exposure team keeps it."""

    code: str
    name: str
    phone: str
    window_days: int
    grace_days: int
    attempts: int
    status: RollingExposureRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExposureRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingExposureRollupStatus) -> bool:
        match self.status:
            case RollingExposureRollupStatus.DRAFT:
                match next_:
                    case RollingExposureRollupStatus.SUSPENDED:
                        return True
                return False
            case RollingExposureRollupStatus.PENDING:
                match next_:
                    case RollingExposureRollupStatus.ACTIVE:
                        return True
                return False
            case RollingExposureRollupStatus.ACTIVE:
                return next_ == RollingExposureRollupStatus.CLOSED
            case RollingExposureRollupStatus.SUSPENDED:
                return next_ == RollingExposureRollupStatus.CLOSED
        return False

    def move_to(self, next_: RollingExposureRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling exposure rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling exposure rollup'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.window_days), 2)

    def copy(self) -> RollingExposureRollup:
        return RollingExposureRollup(
            code=self.code,
            name=self.name,
            phone=self.phone,
            window_days=self.window_days,
            grace_days=self.grace_days,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_exposure_rollup(code: str, name: str) -> RollingExposureRollup:
    """Starts a rolling exposure rollup in status draft."""
    return RollingExposureRollup(
        code=code,
        name=name,
        phone="",
        window_days=0,
        grace_days=0,
        attempts=0,
        status=RollingExposureRollupStatus.DRAFT,
    )


class RollingExposureRollupRule(Protocol):
    """A rule a rolling exposure rollup must pass. Check returns its problems, or none."""

    def check(self, item: RollingExposureRollup) -> list[str]: ...


@dataclass
class RollingExposureRollupAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RollingExposureRollup) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RollingExposureRollupGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollingExposureRollup) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class RollingExposureRollupRequiredPhoneRule:
    message: str

    def check(self, item: RollingExposureRollup) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureRollupValidator:
    """Runs every rule of a rolling exposure rollup."""

    rules: list[RollingExposureRollupRule]

    def validate(self, item: RollingExposureRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingExposureRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExposureRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_exposure_rollup_validator() -> RollingExposureRollupValidator:
    return RollingExposureRollupValidator(
        rules=[RollingExposureRollupAttemptsRangeRule(min=32, max=255), RollingExposureRollupGraceDaysRangeRule(min=80, max=255), RollingExposureRollupRequiredPhoneRule(message="rolling exposure rollup needs this field")],
    )


class RollingExposureRollupFactor(Protocol):
    """One step of the rolling exposure rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExposureRollup, value: float) -> float: ...


@dataclass
class FlaggedRollingExposureRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingExposureRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingExposureRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExposureRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingExposureRollupGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: RollingExposureRollup, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class NameRollingExposureRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingExposureRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRollingExposureRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingExposureRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRollingExposureRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingExposureRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingExposureRollupEngine:
    """Runs the rolling exposure rollup steps in order and keeps a trace of each."""

    steps: list[RollingExposureRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingExposureRollup) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingExposureRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_exposure_rollup_engine(flags: Registry) -> RollingExposureRollupEngine:
    return RollingExposureRollupEngine(
        steps=[FlaggedRollingExposureRollupAdjuster(flags=flags, flag="rolling-exposure-rollup-default", percent=4.3), PercentRollingExposureRollupAdjuster(percent=-10.4), RollingExposureRollupGraceDaysOffsetAdjuster(weight=0.33), NameRollingExposureRollupAdjuster(factors={"central": 1.1}), RoundingRollingExposureRollupAdjuster(step=0.1), MinimumRollingExposureRollupAdjuster(minimum=12.7)],
        trace=[],
        floor=2.3,
        ceiling=12404.1,
    )


def normalize_rolling_exposure_rollup_code(code: str) -> str:
    """Puts a rolling exposure rollup code in its canonical RER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RER-"):
        return clean
    return f"RER-{clean.replace(' ', '-')}"


def rolling_exposure_rollup_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_rolling_exposure_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-exposure-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
