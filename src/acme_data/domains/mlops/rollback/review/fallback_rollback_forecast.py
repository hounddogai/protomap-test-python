"""Fallback rollback forecasts: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackRollbackForecastStatus(StrEnum):
    """Where a fallback rollback forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackRollbackForecast:
    """The record of a fallback rollback forecast and its current status."""

    code: str
    title: str
    approved: bool
    dataset_id: str
    accuracy: float
    owner_id: str
    floor_value: float
    amount: float
    status: FallbackRollbackForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRollbackForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackRollbackForecastStatus) -> bool:
        match self.status:
            case FallbackRollbackForecastStatus.REQUESTED:
                return next_ == FallbackRollbackForecastStatus.REVOKED or next_ == FallbackRollbackForecastStatus.EXPIRED
            case FallbackRollbackForecastStatus.GRANTED:
                return next_ == FallbackRollbackForecastStatus.REVOKED or next_ == FallbackRollbackForecastStatus.EXPIRED
            case FallbackRollbackForecastStatus.REVOKED:
                match next_:
                    case FallbackRollbackForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackRollbackForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rollback forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback rollback forecast'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.amount - self.floor_value, 2)

    def copy(self) -> FallbackRollbackForecast:
        return FallbackRollbackForecast(
            code=self.code,
            title=self.title,
            approved=self.approved,
            dataset_id=self.dataset_id,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            floor_value=self.floor_value,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_rollback_forecast(code: str, title: str) -> FallbackRollbackForecast:
    """Starts a fallback rollback forecast in status requested."""
    return FallbackRollbackForecast(
        code=code,
        title=title,
        approved=False,
        dataset_id="",
        accuracy=0.0,
        owner_id="",
        floor_value=0.0,
        amount=0.0,
        status=FallbackRollbackForecastStatus.REQUESTED,
    )


class FallbackRollbackForecastRule(Protocol):
    """A rule a fallback rollback forecast must pass. Check returns its problems, or none."""

    def check(self, item: FallbackRollbackForecast) -> list[str]: ...


@dataclass
class FallbackRollbackForecastFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: FallbackRollbackForecast) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackRollbackForecastDatasetIdLengthRule:
    max_length: int

    def check(self, item: FallbackRollbackForecast) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackRollbackForecastCodePrefixRule:
    prefix: str

    def check(self, item: FallbackRollbackForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackRollbackForecastRequiredDatasetIdRule:
    message: str

    def check(self, item: FallbackRollbackForecast) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackRollbackForecastValidator:
    """Runs every rule of a fallback rollback forecast."""

    rules: list[FallbackRollbackForecastRule]

    def validate(self, item: FallbackRollbackForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackRollbackForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackRollbackForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_rollback_forecast_validator() -> FallbackRollbackForecastValidator:
    return FallbackRollbackForecastValidator(
        rules=[FallbackRollbackForecastFloorValueRangeRule(min=5.9, max=4422.8), FallbackRollbackForecastDatasetIdLengthRule(max_length=80), FallbackRollbackForecastCodePrefixRule(prefix="X"), FallbackRollbackForecastRequiredDatasetIdRule(message="fallback rollback forecast needs an entry")],
    )


class FallbackRollbackForecastFactor(Protocol):
    """One step of the fallback rollback forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRollbackForecast, value: float) -> float: ...


@dataclass
class FlaggedFallbackRollbackForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRollbackForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackRollbackForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRollbackForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackRollbackForecastAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: FallbackRollbackForecast, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class TitleFallbackRollbackForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: FallbackRollbackForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackRollbackForecastEngine:
    """Runs the fallback rollback forecast steps in order and keeps a trace of each."""

    steps: list[FallbackRollbackForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackRollbackForecast) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[FallbackRollbackForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_rollback_forecast_engine(flags: Registry) -> FallbackRollbackForecastEngine:
    return FallbackRollbackForecastEngine(
        steps=[FlaggedFallbackRollbackForecastAdjuster(flags=flags, flag="fallback-rollback-forecast-global", percent=-0.1), CapFallbackRollbackForecastAdjuster(cap=20364.0), FallbackRollbackForecastAccuracyOffsetAdjuster(weight=1.01), TitleFallbackRollbackForecastAdjuster(factors={"south": 1.36})],
        trace=[],
        floor=2.3,
        ceiling=70050.1,
    )


def probe_fallback_rollback_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-rollback-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_rollback_forecast(score: float) -> str:
    """Names the band a fallback rollback forecast score falls in."""
    if score < 12.3:
        return "ok"
    if score < 17.5:
        return "medium"
    if score < 58.4:
        return "low"
    return "minimal"


def merge_fallback_rollback_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
