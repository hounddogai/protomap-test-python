"""Tiered cell run forecasts: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredCellRunForecastStatus(StrEnum):
    """Where a tiered cell run forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredCellRunForecast:
    """The record of a tiered cell run forecast and its current status."""

    code: str
    title: str
    margin: float
    sample_rate: float
    cost: float
    partition: str
    column: str
    status: TieredCellRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCellRunForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredCellRunForecastStatus) -> bool:
        match self.status:
            case TieredCellRunForecastStatus.PLANNED:
                return next_ == TieredCellRunForecastStatus.COMPLETED
            case TieredCellRunForecastStatus.SCHEDULED:
                return next_ == TieredCellRunForecastStatus.IN_PROGRESS or next_ == TieredCellRunForecastStatus.COMPLETED
            case TieredCellRunForecastStatus.IN_PROGRESS:
                match next_:
                    case TieredCellRunForecastStatus.COMPLETED:
                        return True
                return False
            case TieredCellRunForecastStatus.COMPLETED:
                match next_:
                    case TieredCellRunForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredCellRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered cell run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(self.cost + self.sample_rate, 2)

    def copy(self) -> TieredCellRunForecast:
        return TieredCellRunForecast(
            code=self.code,
            title=self.title,
            margin=self.margin,
            sample_rate=self.sample_rate,
            cost=self.cost,
            partition=self.partition,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_cell_run_forecast(code: str, title: str) -> TieredCellRunForecast:
    """Starts a tiered cell run forecast in status planned."""
    return TieredCellRunForecast(
        code=code,
        title=title,
        margin=0.0,
        sample_rate=0.0,
        cost=0.0,
        partition="",
        column="",
        status=TieredCellRunForecastStatus.PLANNED,
    )


class TieredCellRunForecastRule(Protocol):
    """A rule a tiered cell run forecast must pass. Check returns its problems, or none."""

    def check(self, item: TieredCellRunForecast) -> list[str]: ...


@dataclass
class TieredCellRunForecastCodeLengthRule:
    max_length: int

    def check(self, item: TieredCellRunForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCellRunForecastRequiredTitleRule:
    message: str

    def check(self, item: TieredCellRunForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCellRunForecastSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredCellRunForecast) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredCellRunForecastValidator:
    """Runs every rule of a tiered cell run forecast."""

    rules: list[TieredCellRunForecastRule]

    def validate(self, item: TieredCellRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredCellRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCellRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_cell_run_forecast_validator() -> TieredCellRunForecastValidator:
    return TieredCellRunForecastValidator(
        rules=[TieredCellRunForecastCodeLengthRule(max_length=64), TieredCellRunForecastRequiredTitleRule(message="tiered cell run forecast needs a value"), TieredCellRunForecastSampleRateRangeRule(min=1.7, max=447.6)],
    )


@dataclass
class TieredCellRunForecastView:
    """How screens and exports show a tiered cell run forecast."""

    code: str
    title: str
    margin: str
    sample_rate: str
    cost_text: str
    partition: str
    column_text: str
    status_label: str


def to_tiered_cell_run_forecast_view(item: TieredCellRunForecast) -> TieredCellRunForecastView:
    return TieredCellRunForecastView(
        code=item.code,
        title=truncate(item.title, 80),
        margin=format(item.margin, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        cost_text=format(item.cost, ".2f"),
        partition=item.partition,
        column_text=truncate(item.column, 80),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_cell_run_forecast_views(items: list[TieredCellRunForecast]) -> list[TieredCellRunForecastView]:
    views: list[TieredCellRunForecastView] = []
    for item in items:
        views.append(to_tiered_cell_run_forecast_view(item))
    return views


def sum_tiered_cell_run_forecast_view(view: TieredCellRunForecastView) -> float:
    parsed_margin = float(view.margin)
    parsed_sample_rate = float(view.sample_rate)
    parsed_cost = float(view.cost_text)
    return parsed_margin + parsed_sample_rate + parsed_cost


def probe_tiered_cell_run_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-cell-run-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_tiered_cell_run_forecast(score: float) -> str:
    """Names the band a tiered cell run forecast score falls in."""
    if score < 34.2:
        return "critical"
    if score < 46.7:
        return "medium"
    if score < 76.2:
        return "watch"
    return "high"


def tiered_cell_run_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76355.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76355.0:
            break
        spent += amount
        accepted += 1
    return accepted
