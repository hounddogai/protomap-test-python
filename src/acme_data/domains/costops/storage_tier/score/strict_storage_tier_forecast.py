"""Strict storage tier forecasts: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class StrictStorageTierForecastStatus(StrEnum):
    """Where a strict storage tier forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictStorageTierForecast:
    """A strict storage tier forecast as the storage tier team keeps it."""

    code: str
    name: str
    summary: str
    source: str
    schema_version: int
    grace_days: int
    updated_at: int
    quantity: int
    ceiling: float
    dataset_id: str
    weight: float
    status: StrictStorageTierForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStorageTierForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictStorageTierForecastStatus) -> bool:
        match self.status:
            case StrictStorageTierForecastStatus.PROPOSED:
                return next_ == StrictStorageTierForecastStatus.WITHDRAWN
            case StrictStorageTierForecastStatus.APPROVED:
                return next_ == StrictStorageTierForecastStatus.REJECTED or next_ == StrictStorageTierForecastStatus.WITHDRAWN
            case StrictStorageTierForecastStatus.REJECTED:
                match next_:
                    case StrictStorageTierForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictStorageTierForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict storage tier forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(self.ceiling + float(self.updated_at), 2)

    def copy(self) -> StrictStorageTierForecast:
        return StrictStorageTierForecast(
            code=self.code,
            name=self.name,
            summary=self.summary,
            source=self.source,
            schema_version=self.schema_version,
            grace_days=self.grace_days,
            updated_at=self.updated_at,
            quantity=self.quantity,
            ceiling=self.ceiling,
            dataset_id=self.dataset_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_storage_tier_forecast(code: str, name: str) -> StrictStorageTierForecast:
    """Starts a strict storage tier forecast in status proposed."""
    return StrictStorageTierForecast(
        code=code,
        name=name,
        summary="",
        source="",
        schema_version=0,
        grace_days=0,
        updated_at=0,
        quantity=0,
        ceiling=0.0,
        dataset_id="",
        weight=0.0,
        status=StrictStorageTierForecastStatus.PROPOSED,
    )


class StrictStorageTierForecastRule(Protocol):
    """A rule a strict storage tier forecast must pass. Check returns its problems, or none."""

    def check(self, item: StrictStorageTierForecast) -> list[str]: ...


@dataclass
class StrictStorageTierForecastRequiredCodeRule:
    message: str

    def check(self, item: StrictStorageTierForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStorageTierForecastQuantityRangeRule:
    min: int
    max: int

    def check(self, item: StrictStorageTierForecast) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class StrictStorageTierForecastGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictStorageTierForecast) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictStorageTierForecastRequiredSummaryRule:
    message: str

    def check(self, item: StrictStorageTierForecast) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStorageTierForecastValidator:
    """Runs every rule of a strict storage tier forecast."""

    rules: list[StrictStorageTierForecastRule]

    def validate(self, item: StrictStorageTierForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictStorageTierForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictStorageTierForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_storage_tier_forecast_validator() -> StrictStorageTierForecastValidator:
    return StrictStorageTierForecastValidator(
        rules=[StrictStorageTierForecastRequiredCodeRule(message="strict storage tier forecast needs a value"), StrictStorageTierForecastQuantityRangeRule(min=1000, max=1000), StrictStorageTierForecastGraceDaysRangeRule(min=120, max=255), StrictStorageTierForecastRequiredSummaryRule(message="strict storage tier forecast needs an entry")],
    )


class StrictStorageTierForecastFactor(Protocol):
    """One step of the strict storage tier forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictStorageTierForecast, value: float) -> float: ...


@dataclass
class TieredStrictStorageTierForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictStorageTierForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictStorageTierForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictStorageTierForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceStrictStorageTierForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: StrictStorageTierForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictStorageTierForecastEngine:
    """Runs the strict storage tier forecast steps in order and keeps a trace of each."""

    steps: list[StrictStorageTierForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictStorageTierForecast) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictStorageTierForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_storage_tier_forecast_engine(flags: Registry) -> StrictStorageTierForecastEngine:
    return StrictStorageTierForecastEngine(
        steps=[TieredStrictStorageTierForecastAdjuster(bounds=[2289.0, 9755.0], rates=[0.87, 1.06]), FlaggedStrictStorageTierForecastAdjuster(flags=flags, flag="strict-storage-tier-forecast-seasonal", percent=-0.2), SourceStrictStorageTierForecastAdjuster(factors={"east": 0.89, "north": 1.24})],
        trace=[],
        floor=4.7,
        ceiling=19026.0,
    )


def strict_storage_tier_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57373.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57373.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_storage_tier_forecast(score: float) -> str:
    """Names the band a strict storage tier forecast score falls in."""
    if score < 5.0:
        return "critical"
    if score < 59.3:
        return "high"
    if score < 71.6:
        return "watch"
    return "ok"


def strict_storage_tier_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def strict_storage_tier_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
