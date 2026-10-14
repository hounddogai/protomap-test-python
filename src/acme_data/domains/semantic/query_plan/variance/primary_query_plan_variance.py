"""Primary query plan variances: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryQueryPlanVarianceStatus(StrEnum):
    """Where a primary query plan variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryQueryPlanVariance:
    """A primary query plan variance as the query plan team keeps it."""

    code: str
    title: str
    pinned: bool
    capacity: int
    window_days: int
    maximum: float
    limit: int
    ends_at: int
    status: PrimaryQueryPlanVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryPlanVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryPlanVarianceStatus) -> bool:
        match self.status:
            case PrimaryQueryPlanVarianceStatus.DRAFT:
                match next_:
                    case PrimaryQueryPlanVarianceStatus.ACTIVE | PrimaryQueryPlanVarianceStatus.SUSPENDED:
                        return True
                return False
            case PrimaryQueryPlanVarianceStatus.PENDING:
                return next_ == PrimaryQueryPlanVarianceStatus.ACTIVE
            case PrimaryQueryPlanVarianceStatus.ACTIVE:
                match next_:
                    case PrimaryQueryPlanVarianceStatus.SUSPENDED | PrimaryQueryPlanVarianceStatus.CLOSED:
                        return True
                return False
            case PrimaryQueryPlanVarianceStatus.SUSPENDED:
                match next_:
                    case PrimaryQueryPlanVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryQueryPlanVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query plan variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_load(self) -> float:
        return round(self.maximum - float(self.limit), 2)

    def copy(self) -> PrimaryQueryPlanVariance:
        return PrimaryQueryPlanVariance(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            capacity=self.capacity,
            window_days=self.window_days,
            maximum=self.maximum,
            limit=self.limit,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_query_plan_variance(code: str, title: str) -> PrimaryQueryPlanVariance:
    """Starts a primary query plan variance in status draft."""
    return PrimaryQueryPlanVariance(
        code=code,
        title=title,
        pinned=False,
        capacity=0,
        window_days=0,
        maximum=0.0,
        limit=0,
        ends_at=0,
        status=PrimaryQueryPlanVarianceStatus.DRAFT,
    )


class PrimaryQueryPlanVarianceRule(Protocol):
    """A rule a primary query plan variance must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryPlanVariance) -> list[str]: ...


@dataclass
class PrimaryQueryPlanVarianceCapacityRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryPlanVariance) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQueryPlanVarianceLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryPlanVariance) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQueryPlanVarianceMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryQueryPlanVariance) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryQueryPlanVarianceValidator:
    """Runs every rule of a primary query plan variance."""

    rules: list[PrimaryQueryPlanVarianceRule]

    def validate(self, item: PrimaryQueryPlanVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryQueryPlanVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryPlanVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_plan_variance_validator() -> PrimaryQueryPlanVarianceValidator:
    return PrimaryQueryPlanVarianceValidator(
        rules=[PrimaryQueryPlanVarianceCapacityRangeRule(min=64, max=120), PrimaryQueryPlanVarianceLimitRangeRule(min=80, max=255), PrimaryQueryPlanVarianceMaximumRangeRule(min=9.9, max=4454.4)],
    )


class PrimaryQueryPlanVarianceModifier(Protocol):
    """One step of the primary query plan variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQueryPlanVariance, value: float) -> float: ...


@dataclass
class PrimaryQueryPlanVarianceLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: PrimaryQueryPlanVariance, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TitlePrimaryQueryPlanVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryQueryPlanVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPrimaryQueryPlanVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryQueryPlanVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryQueryPlanVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryQueryPlanVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryQueryPlanVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryQueryPlanVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryQueryPlanVarianceEngine:
    """Runs the primary query plan variance steps in order and keeps a trace of each."""

    steps: list[PrimaryQueryPlanVarianceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryQueryPlanVariance) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryQueryPlanVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_query_plan_variance_engine() -> PrimaryQueryPlanVarianceEngine:
    return PrimaryQueryPlanVarianceEngine(
        steps=[PrimaryQueryPlanVarianceLimitOffsetAdjuster(weight=0.17), TitlePrimaryQueryPlanVarianceAdjuster(factors={"south": 0.7}), TieredPrimaryQueryPlanVarianceAdjuster(bounds=[870.0, 1110.0], rates=[1.07, 0.86]), PercentPrimaryQueryPlanVarianceAdjuster(percent=14.0), RoundingPrimaryQueryPlanVarianceAdjuster(step=0.5)],
        trace=[],
        floor=3.4,
        ceiling=53938.6,
    )


def primary_query_plan_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_query_plan_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
