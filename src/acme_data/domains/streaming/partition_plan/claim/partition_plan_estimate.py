"""Partition plan estimates: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class PartitionPlanEstimateStatus(StrEnum):
    """Where a partition plan estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PartitionPlanEstimate:
    """One partition plan estimate, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    country: str
    limit: int
    status: PartitionPlanEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanEstimateStatus) -> bool:
        match self.status:
            case PartitionPlanEstimateStatus.REQUESTED:
                match next_:
                    case PartitionPlanEstimateStatus.GRANTED | PartitionPlanEstimateStatus.EXPIRED:
                        return True
                return False
            case PartitionPlanEstimateStatus.GRANTED:
                return next_ == PartitionPlanEstimateStatus.REVOKED or next_ == PartitionPlanEstimateStatus.EXPIRED
            case PartitionPlanEstimateStatus.REVOKED:
                match next_:
                    case PartitionPlanEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'partition plan estimate'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.expires_at) * float(self.limit), 2)

    def copy(self) -> PartitionPlanEstimate:
        return PartitionPlanEstimate(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            country=self.country,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_partition_plan_estimate(code: str, title: str) -> PartitionPlanEstimate:
    """Starts a partition plan estimate in status requested."""
    return PartitionPlanEstimate(
        code=code,
        title=title,
        expires_at=0,
        country="",
        limit=0,
        status=PartitionPlanEstimateStatus.REQUESTED,
    )


class PartitionPlanEstimateRule(Protocol):
    """A rule a partition plan estimate must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanEstimate) -> list[str]: ...


@dataclass
class PartitionPlanEstimateCountryLengthRule:
    max_length: int

    def check(self, item: PartitionPlanEstimate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanEstimateAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PartitionPlanEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class PartitionPlanEstimateRequiredTitleRule:
    message: str

    def check(self, item: PartitionPlanEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanEstimateLimitRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanEstimate) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanEstimateRequiredCountryRule:
    message: str

    def check(self, item: PartitionPlanEstimate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanEstimateValidator:
    """Runs every rule of a partition plan estimate."""

    rules: list[PartitionPlanEstimateRule]

    def validate(self, item: PartitionPlanEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_estimate_validator() -> PartitionPlanEstimateValidator:
    return PartitionPlanEstimateValidator(
        rules=[PartitionPlanEstimateCountryLengthRule(max_length=3600), PartitionPlanEstimateAllowedTitleRule(allowed=["strict", "pending", "pending"]), PartitionPlanEstimateRequiredTitleRule(message="partition plan estimate needs an entry"), PartitionPlanEstimateLimitRangeRule(min=3600, max=3600), PartitionPlanEstimateRequiredCountryRule(message="partition plan estimate needs an entry")],
    )


class PartitionPlanEstimateModifier(Protocol):
    """One step of the partition plan estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanEstimate, value: float) -> float: ...


@dataclass
class PercentPartitionPlanEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryPartitionPlanEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PartitionPlanEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPartitionPlanEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanEstimateExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: PartitionPlanEstimate, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumPartitionPlanEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapPartitionPlanEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PartitionPlanEstimateEngine:
    """Runs the partition plan estimate steps in order and keeps a trace of each."""

    steps: list[PartitionPlanEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanEstimate) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PartitionPlanEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_estimate_engine(flags: Registry) -> PartitionPlanEstimateEngine:
    return PartitionPlanEstimateEngine(
        steps=[PercentPartitionPlanEstimateAdjuster(percent=3.9), CountryPartitionPlanEstimateAdjuster(factors={"west": 0.92, "central": 1.02, "online": 0.77}), FlaggedPartitionPlanEstimateAdjuster(flags=flags, flag="partition-plan-estimate-rolling", percent=-6.4), PartitionPlanEstimateExpiresAtOffsetAdjuster(weight=0.21), MinimumPartitionPlanEstimateAdjuster(minimum=29.6), CapPartitionPlanEstimateAdjuster(cap=20635.0)],
        trace=[],
        floor=4.3,
        ceiling=21773.1,
    )


def partition_plan_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def partition_plan_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
