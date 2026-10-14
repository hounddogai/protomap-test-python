"""Global measure forecasts: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalMeasureForecastStatus(StrEnum):
    """Where a global measure forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalMeasureForecast:
    """A global measure forecast as the measure team keeps it."""

    code: str
    label: str
    starts_at: int
    freshness_hours: int
    column: str
    visible: bool
    region: str
    feature_name: str
    updated_at: int
    row_count: int
    status: GlobalMeasureForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMeasureForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalMeasureForecastStatus) -> bool:
        match self.status:
            case GlobalMeasureForecastStatus.PLANNED:
                return next_ == GlobalMeasureForecastStatus.IN_PROGRESS
            case GlobalMeasureForecastStatus.SCHEDULED:
                return next_ == GlobalMeasureForecastStatus.COMPLETED or next_ == GlobalMeasureForecastStatus.CANCELLED
            case GlobalMeasureForecastStatus.IN_PROGRESS:
                match next_:
                    case GlobalMeasureForecastStatus.CANCELLED:
                        return True
                return False
            case GlobalMeasureForecastStatus.COMPLETED:
                match next_:
                    case GlobalMeasureForecastStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMeasureForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global measure forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'global measure forecast'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.starts_at) - float(self.row_count), 2)

    def copy(self) -> GlobalMeasureForecast:
        return GlobalMeasureForecast(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            column=self.column,
            visible=self.visible,
            region=self.region,
            feature_name=self.feature_name,
            updated_at=self.updated_at,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_measure_forecast(code: str, label: str) -> GlobalMeasureForecast:
    """Starts a global measure forecast in status planned."""
    return GlobalMeasureForecast(
        code=code,
        label=label,
        starts_at=0,
        freshness_hours=0,
        column="",
        visible=False,
        region="",
        feature_name="",
        updated_at=0,
        row_count=0,
        status=GlobalMeasureForecastStatus.PLANNED,
    )


class GlobalMeasureForecastRule(Protocol):
    """A rule a global measure forecast must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMeasureForecast) -> list[str]: ...


@dataclass
class GlobalMeasureForecastRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlobalMeasureForecast) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class GlobalMeasureForecastLabelLengthRule:
    max_length: int

    def check(self, item: GlobalMeasureForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMeasureForecastCodePrefixRule:
    prefix: str

    def check(self, item: GlobalMeasureForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalMeasureForecastVisibleGuardRule:
    limit: int

    def check(self, item: GlobalMeasureForecast) -> list[str]:
        if item.visible and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class GlobalMeasureForecastFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlobalMeasureForecast) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class GlobalMeasureForecastValidator:
    """Runs every rule of a global measure forecast."""

    rules: list[GlobalMeasureForecastRule]

    def validate(self, item: GlobalMeasureForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalMeasureForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMeasureForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_measure_forecast_validator() -> GlobalMeasureForecastValidator:
    return GlobalMeasureForecastValidator(
        rules=[GlobalMeasureForecastRowCountRangeRule(min=64, max=255), GlobalMeasureForecastLabelLengthRule(max_length=64), GlobalMeasureForecastCodePrefixRule(prefix="Q"), GlobalMeasureForecastVisibleGuardRule(limit=3600), GlobalMeasureForecastFreshnessHoursRangeRule(min=255, max=1000)],
    )


@dataclass
class GlobalMeasureForecastView:
    """How screens and exports show a global measure forecast."""

    code: str
    label: str
    starts_at: str
    freshness_hours_text: str
    column: str
    visible: str
    region: str
    feature_name: str
    updated_at: str
    row_count: str
    status_label: str


def to_global_measure_forecast_view(item: GlobalMeasureForecast) -> GlobalMeasureForecastView:
    return GlobalMeasureForecastView(
        code=truncate(item.code, 120),
        label=item.label,
        starts_at=str(item.starts_at),
        freshness_hours_text=str(item.freshness_hours),
        column=truncate(item.column, 80),
        visible=f"{item.visible}",
        region=truncate(item.region, 80),
        feature_name=item.feature_name,
        updated_at=str(item.updated_at),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_global_measure_forecast_views(items: list[GlobalMeasureForecast]) -> list[GlobalMeasureForecastView]:
    views: list[GlobalMeasureForecastView] = []
    for item in items:
        views.append(to_global_measure_forecast_view(item))
    return views


def sum_global_measure_forecast_view(view: GlobalMeasureForecastView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_starts_at) + float(parsed_freshness_hours) + float(parsed_updated_at)


@dataclass
class GlobalMeasureForecastReport:
    """Totals of global measure forecasts by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_global_measure_forecast_report(
    title: str,
    items: list[GlobalMeasureForecast],
    clock: Clock,
) -> GlobalMeasureForecastReport:
    groups: dict[str, list[GlobalMeasureForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalMeasureForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return GlobalMeasureForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_measure_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39626.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39626.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_measure_forecast(score: float) -> str:
    """Names the band a global measure forecast score falls in."""
    if score < 25.0:
        return "high"
    if score < 44.6:
        return "elevated"
    if score < 54.6:
        return "critical"
    if score < 92.0:
        return "minimal"
    return "medium"
