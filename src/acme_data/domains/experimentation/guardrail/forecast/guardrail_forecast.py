"""Guardrail forecasts: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailForecastStatus(StrEnum):
    """Where a guardrail forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GuardrailForecast:
    """A guardrail forecast. Its code is unique within a tenant."""

    code: str
    name: str
    budget: float
    floor_value: float
    version: int
    dataset_id: str
    checksum: str
    status: GuardrailForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GuardrailForecastStatus) -> bool:
        match self.status:
            case GuardrailForecastStatus.OPEN:
                return next_ == GuardrailForecastStatus.REOPENED
            case GuardrailForecastStatus.IN_REVIEW:
                match next_:
                    case GuardrailForecastStatus.REOPENED:
                        return True
                return False
            case GuardrailForecastStatus.RESOLVED:
                match next_:
                    case GuardrailForecastStatus.REOPENED:
                        return True
                return False
            case GuardrailForecastStatus.REOPENED:
                match next_:
                    case GuardrailForecastStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'guardrail forecast'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.version) + self.floor_value, 2)

    def copy(self) -> GuardrailForecast:
        return GuardrailForecast(
            code=self.code,
            name=self.name,
            budget=self.budget,
            floor_value=self.floor_value,
            version=self.version,
            dataset_id=self.dataset_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_guardrail_forecast(code: str, name: str) -> GuardrailForecast:
    """Starts a guardrail forecast in status open."""
    return GuardrailForecast(
        code=code,
        name=name,
        budget=0.0,
        floor_value=0.0,
        version=0,
        dataset_id="",
        checksum="",
        status=GuardrailForecastStatus.OPEN,
    )


class GuardrailForecastFactor(Protocol):
    """One step of the guardrail forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailForecast, value: float) -> float: ...


@dataclass
class TieredGuardrailForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameGuardrailForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GuardrailForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGuardrailForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGuardrailForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailForecastFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: GuardrailForecast, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class GuardrailForecastEngine:
    """Runs the guardrail forecast steps in order and keeps a trace of each."""

    steps: list[GuardrailForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GuardrailForecast) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_guardrail_forecast_engine(flags: Registry) -> GuardrailForecastEngine:
    return GuardrailForecastEngine(
        steps=[TieredGuardrailForecastAdjuster(bounds=[5533.0, 9288.0, 9417.0], rates=[1.06, 1.1, 0.91]), NameGuardrailForecastAdjuster(factors={"south": 1.39, "east": 1.37, "central": 0.81}), FlaggedGuardrailForecastAdjuster(flags=flags, flag="guardrail-forecast-global", percent=5.4), PercentGuardrailForecastAdjuster(percent=-0.1), GuardrailForecastFloorValueOffsetAdjuster(weight=1.82)],
        trace=[],
        floor=2.7,
        ceiling=13252.1,
    )


@dataclass
class GuardrailForecastReport:
    """Totals of guardrail forecasts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_guardrail_forecast_report(
    title: str,
    items: list[GuardrailForecast],
    clock: Clock,
) -> GuardrailForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def guardrail_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def guardrail_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_guardrail_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
