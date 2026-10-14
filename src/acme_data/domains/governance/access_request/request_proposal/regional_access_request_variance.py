"""Regional access request variances: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RegionalAccessRequestVarianceStatus(StrEnum):
    """Where a regional access request variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalAccessRequestVariance:
    """One regional access request variance, with what the planners need to act on it."""

    code: str
    title: str
    country: str
    active: bool
    pinned: bool
    unit: str
    currency: str
    partition: str
    score: float
    status: RegionalAccessRequestVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAccessRequestVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalAccessRequestVarianceStatus) -> bool:
        match self.status:
            case RegionalAccessRequestVarianceStatus.PLANNED:
                match next_:
                    case RegionalAccessRequestVarianceStatus.IN_PROGRESS | RegionalAccessRequestVarianceStatus.COMPLETED:
                        return True
                return False
            case RegionalAccessRequestVarianceStatus.SCHEDULED:
                return next_ == RegionalAccessRequestVarianceStatus.COMPLETED or next_ == RegionalAccessRequestVarianceStatus.CANCELLED
            case RegionalAccessRequestVarianceStatus.IN_PROGRESS:
                return next_ == RegionalAccessRequestVarianceStatus.CANCELLED
            case RegionalAccessRequestVarianceStatus.COMPLETED:
                return next_ == RegionalAccessRequestVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalAccessRequestVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional access request variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional access request variance'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> RegionalAccessRequestVariance:
        return RegionalAccessRequestVariance(
            code=self.code,
            title=self.title,
            country=self.country,
            active=self.active,
            pinned=self.pinned,
            unit=self.unit,
            currency=self.currency,
            partition=self.partition,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_access_request_variance(code: str, title: str) -> RegionalAccessRequestVariance:
    """Starts a regional access request variance in status planned."""
    return RegionalAccessRequestVariance(
        code=code,
        title=title,
        country="",
        active=False,
        pinned=False,
        unit="",
        currency="",
        partition="",
        score=0.0,
        status=RegionalAccessRequestVarianceStatus.PLANNED,
    )


class RegionalAccessRequestVarianceFactor(Protocol):
    """One step of the regional access request variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalAccessRequestVariance, value: float) -> float: ...


@dataclass
class TieredRegionalAccessRequestVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalAccessRequestVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalAccessRequestVarianceScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: RegionalAccessRequestVariance, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedRegionalAccessRequestVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalAccessRequestVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalAccessRequestVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalAccessRequestVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalAccessRequestVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalAccessRequestVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalAccessRequestVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalAccessRequestVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalAccessRequestVarianceEngine:
    """Runs the regional access request variance steps in order and keeps a trace of each."""

    steps: list[RegionalAccessRequestVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalAccessRequestVariance) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RegionalAccessRequestVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_access_request_variance_engine(flags: Registry) -> RegionalAccessRequestVarianceEngine:
    return RegionalAccessRequestVarianceEngine(
        steps=[TieredRegionalAccessRequestVarianceAdjuster(bounds=[432.0, 1093.0, 6245.0, 6912.0], rates=[0.88, 0.81, 0.97, 0.86]), RegionalAccessRequestVarianceScoreOffsetAdjuster(weight=1.22), FlaggedRegionalAccessRequestVarianceAdjuster(flags=flags, flag="regional-access-request-variance-default", percent=5.2), MinimumRegionalAccessRequestVarianceAdjuster(minimum=3.1), RoundingRegionalAccessRequestVarianceAdjuster(step=1.0), PercentRegionalAccessRequestVarianceAdjuster(percent=0.3)],
        trace=[],
        floor=3.9,
        ceiling=84272.3,
    )


def classify_regional_access_request_variance(score: float) -> str:
    """Names the band a regional access request variance score falls in."""
    if score < 45.4:
        return "high"
    if score < 71.8:
        return "watch"
    if score < 85.8:
        return "low"
    if score < 92.3:
        return "minimal"
    return "elevated"


def regional_access_request_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_regional_access_request_variance_code(code: str) -> str:
    """Puts a regional access request variance code in its canonical RARV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RARV-"):
        return clean
    return f"RARV-{clean.replace(' ', '-')}"


def regional_access_request_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71877.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71877.0:
            break
        spent += amount
        accepted += 1
    return accepted
