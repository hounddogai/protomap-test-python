"""Scheduled mapping forecasts: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledMappingForecastStatus(StrEnum):
    """Where a scheduled mapping forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledMappingForecast:
    """One scheduled mapping forecast, with what the planners need to act on it."""

    code: str
    name: str
    ratio: float
    bytes_scanned: int
    accuracy: float
    margin: float
    contact_email: str
    status: ScheduledMappingForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingForecastStatus) -> bool:
        match self.status:
            case ScheduledMappingForecastStatus.DRAFT:
                match next_:
                    case ScheduledMappingForecastStatus.SUSPENDED | ScheduledMappingForecastStatus.CLOSED:
                        return True
                return False
            case ScheduledMappingForecastStatus.PENDING:
                match next_:
                    case ScheduledMappingForecastStatus.ACTIVE | ScheduledMappingForecastStatus.SUSPENDED:
                        return True
                return False
            case ScheduledMappingForecastStatus.ACTIVE:
                match next_:
                    case ScheduledMappingForecastStatus.CLOSED:
                        return True
                return False
            case ScheduledMappingForecastStatus.SUSPENDED:
                return next_ == ScheduledMappingForecastStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledMappingForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled mapping forecast'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.margin + self.ratio, 2)

    def copy(self) -> ScheduledMappingForecast:
        return ScheduledMappingForecast(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            accuracy=self.accuracy,
            margin=self.margin,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_mapping_forecast(code: str, name: str) -> ScheduledMappingForecast:
    """Starts a scheduled mapping forecast in status draft."""
    return ScheduledMappingForecast(
        code=code,
        name=name,
        ratio=0.0,
        bytes_scanned=0,
        accuracy=0.0,
        margin=0.0,
        contact_email="",
        status=ScheduledMappingForecastStatus.DRAFT,
    )


class ScheduledMappingForecastRule(Protocol):
    """A rule a scheduled mapping forecast must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMappingForecast) -> list[str]: ...


@dataclass
class ScheduledMappingForecastRequiredCodeRule:
    message: str

    def check(self, item: ScheduledMappingForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingForecastAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledMappingForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class ScheduledMappingForecastMarginRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledMappingForecast) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMappingForecastCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledMappingForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMappingForecastValidator:
    """Runs every rule of a scheduled mapping forecast."""

    rules: list[ScheduledMappingForecastRule]

    def validate(self, item: ScheduledMappingForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMappingForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMappingForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_mapping_forecast_validator() -> ScheduledMappingForecastValidator:
    return ScheduledMappingForecastValidator(
        rules=[ScheduledMappingForecastRequiredCodeRule(message="scheduled mapping forecast needs an entry"), ScheduledMappingForecastAllowedNameRule(allowed=["rolling", "pending"]), ScheduledMappingForecastMarginRangeRule(min=4.0, max=565.3), ScheduledMappingForecastCodeLengthRule(max_length=255)],
    )


class ScheduledMappingForecastAdjuster(Protocol):
    """One step of the scheduled mapping forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMappingForecast, value: float) -> float: ...


@dataclass
class RoundingScheduledMappingForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMappingForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledMappingForecastRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ScheduledMappingForecast, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class NameScheduledMappingForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledMappingForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredScheduledMappingForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledMappingForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentScheduledMappingForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMappingForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledMappingForecastEngine:
    """Runs the scheduled mapping forecast steps in order and keeps a trace of each."""

    steps: list[ScheduledMappingForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledMappingForecast) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMappingForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_mapping_forecast_engine() -> ScheduledMappingForecastEngine:
    return ScheduledMappingForecastEngine(
        steps=[RoundingScheduledMappingForecastAdjuster(step=5.0), ScheduledMappingForecastRatioOffsetAdjuster(weight=0.91), NameScheduledMappingForecastAdjuster(factors={"east": 0.95}), TieredScheduledMappingForecastAdjuster(bounds=[646.0, 1817.0, 7317.0, 8169.0], rates=[0.92, 1.01, 0.84, 1.07]), PercentScheduledMappingForecastAdjuster(percent=18.2)],
        trace=[],
        floor=1.8,
        ceiling=50637.1,
    )


@dataclass
class ScheduledMappingForecastView:
    """How screens and exports show a scheduled mapping forecast."""

    code_text: str
    name_text: str
    ratio: str
    bytes_scanned_text: str
    accuracy: str
    margin: str
    contact_email: str
    status_label: str


def to_scheduled_mapping_forecast_view(item: ScheduledMappingForecast) -> ScheduledMappingForecastView:
    return ScheduledMappingForecastView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        ratio=format(item.ratio, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        accuracy=format(item.accuracy, ".2f"),
        margin=format(item.margin, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_mapping_forecast_views(
    items: list[ScheduledMappingForecast],
) -> list[ScheduledMappingForecastView]:
    views: list[ScheduledMappingForecastView] = []
    for item in items:
        views.append(to_scheduled_mapping_forecast_view(item))
    return views


def sum_scheduled_mapping_forecast_view(view: ScheduledMappingForecastView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_ratio + float(parsed_bytes_scanned) + parsed_accuracy


def classify_scheduled_mapping_forecast(score: float) -> str:
    """Names the band a scheduled mapping forecast score falls in."""
    if score < 18.1:
        return "watch"
    if score < 24.0:
        return "high"
    if score < 33.8:
        return "elevated"
    if score < 90.8:
        return "low"
    return "minimal"


def scheduled_mapping_forecast_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
