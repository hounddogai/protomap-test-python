"""Regional view forecasts: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.score.global_measure_metric import GlobalMeasureMetric
from acme_data.domains.semantic.measure.score.measure_score import measure_score_weight
from acme_data.kit.text import normalize, truncate


class RegionalViewForecastStatus(StrEnum):
    """Where a regional view forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalViewForecast:
    """A regional view forecast as the view team keeps it."""

    code: str
    name: str
    discount: float
    priority: int
    region: str
    summary: str
    title: str
    quantity: int
    budget: float
    status: RegionalViewForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalViewForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalViewForecastStatus) -> bool:
        match self.status:
            case RegionalViewForecastStatus.DRAFT:
                return next_ == RegionalViewForecastStatus.ACTIVE
            case RegionalViewForecastStatus.PENDING:
                return next_ == RegionalViewForecastStatus.ACTIVE or next_ == RegionalViewForecastStatus.CLOSED
            case RegionalViewForecastStatus.ACTIVE:
                return next_ == RegionalViewForecastStatus.SUSPENDED or next_ == RegionalViewForecastStatus.CLOSED
            case RegionalViewForecastStatus.SUSPENDED:
                return next_ == RegionalViewForecastStatus.CLOSED
        return False

    def move_to(self, next_: RegionalViewForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional view forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional view forecast'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.budget - float(self.priority), 2)

    def copy(self) -> RegionalViewForecast:
        return RegionalViewForecast(
            code=self.code,
            name=self.name,
            discount=self.discount,
            priority=self.priority,
            region=self.region,
            summary=self.summary,
            title=self.title,
            quantity=self.quantity,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_view_forecast(code: str, name: str) -> RegionalViewForecast:
    """Starts a regional view forecast in status draft."""
    return RegionalViewForecast(
        code=code,
        name=name,
        discount=0.0,
        priority=0,
        region="",
        summary="",
        title="",
        quantity=0,
        budget=0.0,
        status=RegionalViewForecastStatus.DRAFT,
    )


class RegionalViewForecastRule(Protocol):
    """A rule a regional view forecast must pass. Check returns its problems, or none."""

    def check(self, item: RegionalViewForecast) -> list[str]: ...


@dataclass
class RegionalViewForecastRequiredCodeRule:
    message: str

    def check(self, item: RegionalViewForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewForecastRequiredNameRule:
    message: str

    def check(self, item: RegionalViewForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewForecastRequiredSummaryRule:
    message: str

    def check(self, item: RegionalViewForecast) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalViewForecastQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalViewForecast) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RegionalViewForecastAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalViewForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class RegionalViewForecastValidator:
    """Runs every rule of a regional view forecast."""

    rules: list[RegionalViewForecastRule]

    def validate(self, item: RegionalViewForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalViewForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalViewForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_view_forecast_validator() -> RegionalViewForecastValidator:
    return RegionalViewForecastValidator(
        rules=[RegionalViewForecastRequiredCodeRule(message="regional view forecast needs an entry"), RegionalViewForecastRequiredNameRule(message="regional view forecast needs this field"), RegionalViewForecastRequiredSummaryRule(message="regional view forecast needs this field"), RegionalViewForecastQuantityRangeRule(min=32, max=3600), RegionalViewForecastAllowedNameRule(allowed=["capped", "tiered", "seasonal"])],
    )


@dataclass
class RegionalViewForecastView:
    """How screens and exports show a regional view forecast."""

    code_text: str
    name: str
    discount: str
    priority: str
    region: str
    summary: str
    title: str
    quantity_text: str
    budget: str
    status_label: str


def to_regional_view_forecast_view(item: RegionalViewForecast) -> RegionalViewForecastView:
    return RegionalViewForecastView(
        code_text=item.code,
        name=item.name,
        discount=format(item.discount, ".2f"),
        priority=str(item.priority),
        region=truncate(item.region, 64),
        summary=truncate(item.summary, 120),
        title=item.title,
        quantity_text=str(item.quantity),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_view_forecast_views(items: list[RegionalViewForecast]) -> list[RegionalViewForecastView]:
    views: list[RegionalViewForecastView] = []
    for item in items:
        views.append(to_regional_view_forecast_view(item))
    return views


def sum_regional_view_forecast_view(view: RegionalViewForecastView) -> float:
    parsed_discount = float(view.discount)
    parsed_priority = int(view.priority)
    parsed_quantity = int(view.quantity_text)
    return parsed_discount + float(parsed_priority) + float(parsed_quantity)


def normalize_regional_view_forecast_code(code: str) -> str:
    """Puts a regional view forecast code in its canonical RVF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RVF-"):
        return clean
    return f"RVF-{clean.replace(' ', '-')}"


def classify_regional_view_forecast(score: float) -> str:
    """Names the band a regional view forecast score falls in."""
    if score < 5.4:
        return "critical"
    if score < 36.6:
        return "watch"
    if score < 68.7:
        return "elevated"
    return "medium"


def summarize_global_measure_metrics_for_forecast(items: list[GlobalMeasureMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_view_forecasts_from_metric(items: list[GlobalMeasureMetric]) -> list[RegionalViewForecast]:
    out: list[RegionalViewForecast] = []
    for item in items:
        derived = new_regional_view_forecast(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_regional_view_forecast_extra(item: RegionalViewForecast) -> float:
    return measure_score_weight(6, True)
