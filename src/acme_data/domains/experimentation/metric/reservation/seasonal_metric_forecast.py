"""Seasonal metric forecasts: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalMetricForecastStatus(StrEnum):
    """Where a seasonal metric forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalMetricForecast:
    """A seasonal metric forecast. Its code is unique within a tenant."""

    code: str
    title: str
    sample_rate: float
    priority: int
    pinned: bool
    freshness_hours: int
    name: str
    unit: str
    status: SeasonalMetricForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMetricForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalMetricForecastStatus) -> bool:
        match self.status:
            case SeasonalMetricForecastStatus.PROPOSED:
                match next_:
                    case SeasonalMetricForecastStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalMetricForecastStatus.APPROVED:
                return next_ == SeasonalMetricForecastStatus.REJECTED or next_ == SeasonalMetricForecastStatus.WITHDRAWN
            case SeasonalMetricForecastStatus.REJECTED:
                match next_:
                    case SeasonalMetricForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalMetricForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal metric forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.priority) + self.sample_rate, 2)

    def copy(self) -> SeasonalMetricForecast:
        return SeasonalMetricForecast(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            priority=self.priority,
            pinned=self.pinned,
            freshness_hours=self.freshness_hours,
            name=self.name,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_seasonal_metric_forecast(code: str, title: str) -> SeasonalMetricForecast:
    """Starts a seasonal metric forecast in status proposed."""
    return SeasonalMetricForecast(
        code=code,
        title=title,
        sample_rate=0.0,
        priority=0,
        pinned=False,
        freshness_hours=0,
        name="",
        unit="",
        status=SeasonalMetricForecastStatus.PROPOSED,
    )


class SeasonalMetricForecastRule(Protocol):
    """A rule a seasonal metric forecast must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMetricForecast) -> list[str]: ...


@dataclass
class SeasonalMetricForecastSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalMetricForecast) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMetricForecastPriorityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalMetricForecast) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class SeasonalMetricForecastRequiredUnitRule:
    message: str

    def check(self, item: SeasonalMetricForecast) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricForecastValidator:
    """Runs every rule of a seasonal metric forecast."""

    rules: list[SeasonalMetricForecastRule]

    def validate(self, item: SeasonalMetricForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMetricForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMetricForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_metric_forecast_validator() -> SeasonalMetricForecastValidator:
    return SeasonalMetricForecastValidator(
        rules=[SeasonalMetricForecastSampleRateRangeRule(min=5.5, max=4687.3), SeasonalMetricForecastPriorityRangeRule(min=32, max=3600), SeasonalMetricForecastRequiredUnitRule(message="seasonal metric forecast needs this field")],
    )


@dataclass
class SeasonalMetricForecastView:
    """How screens and exports show a seasonal metric forecast."""

    code: str
    title: str
    sample_rate_text: str
    priority_text: str
    pinned_text: str
    freshness_hours: str
    name: str
    unit_text: str
    status_label: str


def to_seasonal_metric_forecast_view(item: SeasonalMetricForecast) -> SeasonalMetricForecastView:
    return SeasonalMetricForecastView(
        code=item.code,
        title=truncate(item.title, 40),
        sample_rate_text=format(item.sample_rate, ".2f"),
        priority_text=str(item.priority),
        pinned_text=f"{item.pinned}",
        freshness_hours=str(item.freshness_hours),
        name=truncate(item.name, 40),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_metric_forecast_views(items: list[SeasonalMetricForecast]) -> list[SeasonalMetricForecastView]:
    views: list[SeasonalMetricForecastView] = []
    for item in items:
        views.append(to_seasonal_metric_forecast_view(item))
    return views


def sum_seasonal_metric_forecast_view(view: SeasonalMetricForecastView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_priority = int(view.priority_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_sample_rate + float(parsed_priority) + float(parsed_freshness_hours)


def seasonal_metric_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def seasonal_metric_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_seasonal_metric_forecast_code(code: str) -> str:
    """Puts a seasonal metric forecast code in its canonical SMF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMF-"):
        return clean
    return f"SMF-{clean.replace(' ', '-')}"


def probe_seasonal_metric_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-metric-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
