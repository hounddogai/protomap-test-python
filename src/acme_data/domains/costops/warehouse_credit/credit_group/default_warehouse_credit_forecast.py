"""Default warehouse credit forecasts: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultWarehouseCreditForecastStatus(StrEnum):
    """Where a default warehouse credit forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultWarehouseCreditForecast:
    """A default warehouse credit forecast. Its code is unique within a tenant."""

    code: str
    title: str
    created_at: int
    country: str
    schema_version: int
    column: str
    bytes_scanned: int
    limit: int
    cost: float
    score: float
    pinned: bool
    status: DefaultWarehouseCreditForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultWarehouseCreditForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultWarehouseCreditForecastStatus) -> bool:
        match self.status:
            case DefaultWarehouseCreditForecastStatus.OPEN:
                return next_ == DefaultWarehouseCreditForecastStatus.IN_REVIEW or next_ == DefaultWarehouseCreditForecastStatus.RESOLVED
            case DefaultWarehouseCreditForecastStatus.IN_REVIEW:
                return next_ == DefaultWarehouseCreditForecastStatus.RESOLVED
            case DefaultWarehouseCreditForecastStatus.RESOLVED:
                match next_:
                    case DefaultWarehouseCreditForecastStatus.REOPENED | DefaultWarehouseCreditForecastStatus.ARCHIVED:
                        return True
                return False
            case DefaultWarehouseCreditForecastStatus.REOPENED:
                match next_:
                    case DefaultWarehouseCreditForecastStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultWarehouseCreditForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default warehouse credit forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'default warehouse credit forecast'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.schema_version) + self.cost, 2)

    def copy(self) -> DefaultWarehouseCreditForecast:
        return DefaultWarehouseCreditForecast(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            country=self.country,
            schema_version=self.schema_version,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            limit=self.limit,
            cost=self.cost,
            score=self.score,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_warehouse_credit_forecast(code: str, title: str) -> DefaultWarehouseCreditForecast:
    """Starts a default warehouse credit forecast in status open."""
    return DefaultWarehouseCreditForecast(
        code=code,
        title=title,
        created_at=0,
        country="",
        schema_version=0,
        column="",
        bytes_scanned=0,
        limit=0,
        cost=0.0,
        score=0.0,
        pinned=False,
        status=DefaultWarehouseCreditForecastStatus.OPEN,
    )


class DefaultWarehouseCreditForecastRule(Protocol):
    """A rule a default warehouse credit forecast must pass. Check returns its problems, or none."""

    def check(self, item: DefaultWarehouseCreditForecast) -> list[str]: ...


@dataclass
class DefaultWarehouseCreditForecastAllowedCountryRule:
    allowed: list[str]

    def check(self, item: DefaultWarehouseCreditForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is out of range"]
        return []


@dataclass
class DefaultWarehouseCreditForecastSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultWarehouseCreditForecast) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultWarehouseCreditForecastCodeLengthRule:
    max_length: int

    def check(self, item: DefaultWarehouseCreditForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultWarehouseCreditForecastCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultWarehouseCreditForecast) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class DefaultWarehouseCreditForecastBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultWarehouseCreditForecast) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultWarehouseCreditForecastTitleLengthRule:
    max_length: int

    def check(self, item: DefaultWarehouseCreditForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultWarehouseCreditForecastValidator:
    """Runs every rule of a default warehouse credit forecast."""

    rules: list[DefaultWarehouseCreditForecastRule]

    def validate(self, item: DefaultWarehouseCreditForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultWarehouseCreditForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultWarehouseCreditForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_warehouse_credit_forecast_validator() -> DefaultWarehouseCreditForecastValidator:
    return DefaultWarehouseCreditForecastValidator(
        rules=[DefaultWarehouseCreditForecastAllowedCountryRule(allowed=[]), DefaultWarehouseCreditForecastSchemaVersionRangeRule(min=64, max=3600), DefaultWarehouseCreditForecastCodeLengthRule(max_length=255), DefaultWarehouseCreditForecastCreatedAtRangeRule(min=1000, max=3600), DefaultWarehouseCreditForecastBytesScannedRangeRule(min=80, max=86400), DefaultWarehouseCreditForecastTitleLengthRule(max_length=120)],
    )


class DefaultWarehouseCreditForecastFactor(Protocol):
    """One step of the default warehouse credit forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultWarehouseCreditForecast, value: float) -> float: ...


@dataclass
class TieredDefaultWarehouseCreditForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultWarehouseCreditForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDefaultWarehouseCreditForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultWarehouseCreditForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryDefaultWarehouseCreditForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DefaultWarehouseCreditForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultWarehouseCreditForecastLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: DefaultWarehouseCreditForecast, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RoundingDefaultWarehouseCreditForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultWarehouseCreditForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDefaultWarehouseCreditForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultWarehouseCreditForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultWarehouseCreditForecastEngine:
    """Runs the default warehouse credit forecast steps in order and keeps a trace of each."""

    steps: list[DefaultWarehouseCreditForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultWarehouseCreditForecast) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultWarehouseCreditForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_warehouse_credit_forecast_engine() -> DefaultWarehouseCreditForecastEngine:
    return DefaultWarehouseCreditForecastEngine(
        steps=[TieredDefaultWarehouseCreditForecastAdjuster(bounds=[423.0, 1764.0, 1963.0], rates=[1.15, 0.93, 0.81]), PercentDefaultWarehouseCreditForecastAdjuster(percent=-15.3), CountryDefaultWarehouseCreditForecastAdjuster(factors={"west": 0.74, "north": 0.94, "south": 0.99}), DefaultWarehouseCreditForecastLimitOffsetAdjuster(weight=1.12), RoundingDefaultWarehouseCreditForecastAdjuster(step=5.0), CapDefaultWarehouseCreditForecastAdjuster(cap=38836.0)],
        trace=[],
        floor=4.0,
        ceiling=12141.2,
    )


@dataclass
class DefaultWarehouseCreditForecastView:
    """How screens and exports show a default warehouse credit forecast."""

    code: str
    title_text: str
    created_at: str
    country: str
    schema_version_text: str
    column: str
    bytes_scanned: str
    limit: str
    cost_text: str
    score: str
    pinned: str
    status_label: str


def to_default_warehouse_credit_forecast_view(
    item: DefaultWarehouseCreditForecast,
) -> DefaultWarehouseCreditForecastView:
    return DefaultWarehouseCreditForecastView(
        code=item.code,
        title_text=item.title,
        created_at=str(item.created_at),
        country=item.country,
        schema_version_text=str(item.schema_version),
        column=truncate(item.column, 120),
        bytes_scanned=str(item.bytes_scanned),
        limit=str(item.limit),
        cost_text=format(item.cost, ".2f"),
        score=format(item.score, ".2f"),
        pinned=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_default_warehouse_credit_forecast_views(
    items: list[DefaultWarehouseCreditForecast],
) -> list[DefaultWarehouseCreditForecastView]:
    views: list[DefaultWarehouseCreditForecastView] = []
    for item in items:
        views.append(to_default_warehouse_credit_forecast_view(item))
    return views


def sum_default_warehouse_credit_forecast_view(view: DefaultWarehouseCreditForecastView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_schema_version = int(view.schema_version_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_created_at) + float(parsed_schema_version) + float(parsed_bytes_scanned)


def merge_default_warehouse_credit_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_warehouse_credit_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60
