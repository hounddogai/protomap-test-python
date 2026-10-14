"""Deployment estimates: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.forecast.batched_evaluation_forecast import (
    BatchedEvaluationForecast,
    normalize_batched_evaluation_forecast_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeploymentEstimateStatus(StrEnum):
    """Where a deployment estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeploymentEstimate:
    """A deployment estimate. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    category: str
    unit: str
    row_count: int
    timezone: str
    contact_email: str
    reviewer: str
    null_ratio: float
    country: str
    status: DeploymentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeploymentEstimateStatus) -> bool:
        match self.status:
            case DeploymentEstimateStatus.REQUESTED:
                match next_:
                    case DeploymentEstimateStatus.EXPIRED:
                        return True
                return False
            case DeploymentEstimateStatus.GRANTED:
                match next_:
                    case DeploymentEstimateStatus.EXPIRED:
                        return True
                return False
            case DeploymentEstimateStatus.REVOKED:
                match next_:
                    case DeploymentEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(self.null_ratio - float(self.row_count), 2)

    def copy(self) -> DeploymentEstimate:
        return DeploymentEstimate(
            code=self.code,
            title=self.title,
            channel=self.channel,
            category=self.category,
            unit=self.unit,
            row_count=self.row_count,
            timezone=self.timezone,
            contact_email=self.contact_email,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_deployment_estimate(code: str, title: str) -> DeploymentEstimate:
    """Starts a deployment estimate in status requested."""
    return DeploymentEstimate(
        code=code,
        title=title,
        channel="",
        category="",
        unit="",
        row_count=0,
        timezone="",
        contact_email="",
        reviewer="",
        null_ratio=0.0,
        country="",
        status=DeploymentEstimateStatus.REQUESTED,
    )


class DeploymentEstimateRule(Protocol):
    """A rule a deployment estimate must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentEstimate) -> list[str]: ...


@dataclass
class DeploymentEstimateRequiredChannelRule:
    message: str

    def check(self, item: DeploymentEstimate) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentEstimateRequiredCategoryRule:
    message: str

    def check(self, item: DeploymentEstimate) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentEstimateRequiredCodeRule:
    message: str

    def check(self, item: DeploymentEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentEstimateChannelLengthRule:
    max_length: int

    def check(self, item: DeploymentEstimate) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentEstimateValidator:
    """Runs every rule of a deployment estimate."""

    rules: list[DeploymentEstimateRule]

    def validate(self, item: DeploymentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_estimate_validator() -> DeploymentEstimateValidator:
    return DeploymentEstimateValidator(
        rules=[DeploymentEstimateRequiredChannelRule(message="deployment estimate needs a value"), DeploymentEstimateRequiredCategoryRule(message="deployment estimate needs a value"), DeploymentEstimateRequiredCodeRule(message="deployment estimate needs a value"), DeploymentEstimateChannelLengthRule(max_length=86400)],
    )


class DeploymentEstimateModifier(Protocol):
    """One step of the deployment estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentEstimate, value: float) -> float: ...


@dataclass
class MinimumDeploymentEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDeploymentEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelDeploymentEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DeploymentEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDeploymentEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DeploymentEstimateRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: DeploymentEstimate, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class DeploymentEstimateEngine:
    """Runs the deployment estimate steps in order and keeps a trace of each."""

    steps: list[DeploymentEstimateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentEstimate) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_estimate_engine() -> DeploymentEstimateEngine:
    return DeploymentEstimateEngine(
        steps=[MinimumDeploymentEstimateAdjuster(minimum=32.8), PercentDeploymentEstimateAdjuster(percent=-20.6), ChannelDeploymentEstimateAdjuster(factors={"west": 1.09, "north": 0.86, "east": 1.01}), TieredDeploymentEstimateAdjuster(bounds=[3487.0, 7053.0], rates=[0.92, 1.1]), DeploymentEstimateRowCountOffsetAdjuster(weight=0.9)],
        trace=[],
        floor=2.1,
        ceiling=22803.6,
    )


@dataclass
class DeploymentEstimateReport:
    """Totals of deployment estimates by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_deployment_estimate_report(
    title: str,
    items: list[DeploymentEstimate],
    clock: Clock,
) -> DeploymentEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return DeploymentEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_deployment_estimate(score: float) -> str:
    """Names the band a deployment estimate score falls in."""
    if score < 27.1:
        return "critical"
    if score < 34.7:
        return "watch"
    if score < 85.1:
        return "ok"
    return "medium"


def deployment_estimate_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_batched_evaluation_forecasts_for_estimate(items: list[BatchedEvaluationForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_deployment_estimates_from_forecast(items: list[BatchedEvaluationForecast]) -> list[DeploymentEstimate]:
    out: list[DeploymentEstimate] = []
    for item in items:
        derived = new_deployment_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_deployment_estimate(item: DeploymentEstimate) -> str:
    return normalize_batched_evaluation_forecast_code(item.code)
