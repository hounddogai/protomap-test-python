"""Scheduled measure forecasts: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.forecast.weighted_view_cycle import (
    WeightedViewCycle,
    weighted_view_cycle_bucket,
)
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledMeasureForecastStatus(StrEnum):
    """Where a scheduled measure forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledMeasureForecast:
    """A scheduled measure forecast as the measure team keeps it."""

    code: str
    name: str
    ends_at: int
    owner_id: str
    model_id: str
    status: ScheduledMeasureForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMeasureForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMeasureForecastStatus) -> bool:
        match self.status:
            case ScheduledMeasureForecastStatus.NEW:
                return next_ == ScheduledMeasureForecastStatus.FAILED
            case ScheduledMeasureForecastStatus.QUEUED:
                return next_ == ScheduledMeasureForecastStatus.RUNNING
            case ScheduledMeasureForecastStatus.RUNNING:
                return next_ == ScheduledMeasureForecastStatus.DONE
            case ScheduledMeasureForecastStatus.DONE:
                return next_ == ScheduledMeasureForecastStatus.FAILED
        return False

    def move_to(self, next_: ScheduledMeasureForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled measure forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> ScheduledMeasureForecast:
        return ScheduledMeasureForecast(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            owner_id=self.owner_id,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_measure_forecast(code: str, name: str) -> ScheduledMeasureForecast:
    """Starts a scheduled measure forecast in status new."""
    return ScheduledMeasureForecast(
        code=code,
        name=name,
        ends_at=0,
        owner_id="",
        model_id="",
        status=ScheduledMeasureForecastStatus.NEW,
    )


class ScheduledMeasureForecastRule(Protocol):
    """A rule a scheduled measure forecast must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMeasureForecast) -> list[str]: ...


@dataclass
class ScheduledMeasureForecastModelIdLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureForecast) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureForecastCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureForecastEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMeasureForecast) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMeasureForecastNameLengthRule:
    max_length: int

    def check(self, item: ScheduledMeasureForecast) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMeasureForecastValidator:
    """Runs every rule of a scheduled measure forecast."""

    rules: list[ScheduledMeasureForecastRule]

    def validate(self, item: ScheduledMeasureForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMeasureForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMeasureForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_measure_forecast_validator() -> ScheduledMeasureForecastValidator:
    return ScheduledMeasureForecastValidator(
        rules=[ScheduledMeasureForecastModelIdLengthRule(max_length=16), ScheduledMeasureForecastCodeLengthRule(max_length=64), ScheduledMeasureForecastEndsAtRangeRule(min=32, max=1000), ScheduledMeasureForecastNameLengthRule(max_length=86400)],
    )


class ScheduledMeasureForecastAdjuster(Protocol):
    """One step of the scheduled measure forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMeasureForecast, value: float) -> float: ...


@dataclass
class PercentScheduledMeasureForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMeasureForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledMeasureForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMeasureForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledMeasureForecastAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledMeasureForecast, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduledMeasureForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledMeasureForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameScheduledMeasureForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledMeasureForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledMeasureForecastEngine:
    """Runs the scheduled measure forecast steps in order and keeps a trace of each."""

    steps: list[ScheduledMeasureForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledMeasureForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMeasureForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_measure_forecast_engine() -> ScheduledMeasureForecastEngine:
    return ScheduledMeasureForecastEngine(
        steps=[PercentScheduledMeasureForecastAdjuster(percent=-17.7), RoundingScheduledMeasureForecastAdjuster(step=0.1), MinimumScheduledMeasureForecastAdjuster(minimum=34.5), TieredScheduledMeasureForecastAdjuster(bounds=[976.0, 2466.0, 3652.0, 6951.0], rates=[0.94, 1.18, 1.09, 1.03]), NameScheduledMeasureForecastAdjuster(factors={"north": 1.23, "south": 1.12})],
        trace=[],
        floor=3.4,
        ceiling=89741.9,
    )


def scheduled_measure_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def scheduled_measure_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12871.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12871.0:
            break
        spent += amount
        accepted += 1
    return accepted


def scheduled_measure_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def scheduled_measure_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_view_cycles_for_forecast(items: list[WeightedViewCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_measure_forecasts_from_cycle(items: list[WeightedViewCycle]) -> list[ScheduledMeasureForecast]:
    out: list[ScheduledMeasureForecast] = []
    for item in items:
        derived = new_scheduled_measure_forecast(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_scheduled_measure_forecast(item: ScheduledMeasureForecast) -> str:
    return weighted_view_cycle_bucket(item.measured_value())
