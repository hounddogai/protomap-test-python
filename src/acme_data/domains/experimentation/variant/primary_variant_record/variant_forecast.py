"""Variant forecasts: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_metric.tiered_analysis_metric import TieredAnalysisMetric
from acme_data.domains.experimentation.analysis.analysis_metric.weighted_analysis_audit import (
    weighted_analysis_audit_bucket,
)
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class VariantForecastStatus(StrEnum):
    """Where a variant forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class VariantForecast:
    """A variant forecast as the variant team keeps it."""

    code: str
    label: str
    weight: float
    limit: int
    updated_at: int
    accuracy: float
    status: VariantForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: VariantForecastStatus) -> bool:
        match self.status:
            case VariantForecastStatus.REQUESTED:
                return next_ == VariantForecastStatus.GRANTED or next_ == VariantForecastStatus.EXPIRED
            case VariantForecastStatus.GRANTED:
                match next_:
                    case VariantForecastStatus.EXPIRED:
                        return True
                return False
            case VariantForecastStatus.REVOKED:
                match next_:
                    case VariantForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'variant forecast'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.limit) * self.accuracy, 2)

    def copy(self) -> VariantForecast:
        return VariantForecast(
            code=self.code,
            label=self.label,
            weight=self.weight,
            limit=self.limit,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_forecast(code: str, label: str) -> VariantForecast:
    """Starts a variant forecast in status requested."""
    return VariantForecast(
        code=code,
        label=label,
        weight=0.0,
        limit=0,
        updated_at=0,
        accuracy=0.0,
        status=VariantForecastStatus.REQUESTED,
    )


class VariantForecastRule(Protocol):
    """A rule a variant forecast must pass. Check returns its problems, or none."""

    def check(self, item: VariantForecast) -> list[str]: ...


@dataclass
class VariantForecastLabelLengthRule:
    max_length: int

    def check(self, item: VariantForecast) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantForecastAllowedCodeRule:
    allowed: list[str]

    def check(self, item: VariantForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class VariantForecastLimitRangeRule:
    min: int
    max: int

    def check(self, item: VariantForecast) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class VariantForecastRequiredCodeRule:
    message: str

    def check(self, item: VariantForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantForecastCodePrefixRule:
    prefix: str

    def check(self, item: VariantForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class VariantForecastValidator:
    """Runs every rule of a variant forecast."""

    rules: list[VariantForecastRule]

    def validate(self, item: VariantForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_forecast_validator() -> VariantForecastValidator:
    return VariantForecastValidator(
        rules=[VariantForecastLabelLengthRule(max_length=1000), VariantForecastAllowedCodeRule(allowed=["global"]), VariantForecastLimitRangeRule(min=80, max=255), VariantForecastRequiredCodeRule(message="variant forecast needs a value"), VariantForecastCodePrefixRule(prefix="REF")],
    )


class VariantForecastAdjuster(Protocol):
    """One step of the variant forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantForecast, value: float) -> float: ...


@dataclass
class CapVariantForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredVariantForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelVariantForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: VariantForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantForecastAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: VariantForecast, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingVariantForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class VariantForecastEngine:
    """Runs the variant forecast steps in order and keeps a trace of each."""

    steps: list[VariantForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: VariantForecast) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_variant_forecast_engine() -> VariantForecastEngine:
    return VariantForecastEngine(
        steps=[CapVariantForecastAdjuster(cap=42323.0), TieredVariantForecastAdjuster(bounds=[649.0, 3971.0, 4687.0, 6518.0], rates=[1.11, 0.86, 1.15, 1.0]), LabelVariantForecastAdjuster(factors={"west": 0.78}), VariantForecastAccuracyOffsetAdjuster(weight=1.38), RoundingVariantForecastAdjuster(step=0.1)],
        trace=[],
        floor=0.5,
        ceiling=97451.8,
    )


@dataclass
class VariantForecastView:
    """How screens and exports show a variant forecast."""

    code: str
    label_text: str
    weight_text: str
    limit_text: str
    updated_at_text: str
    accuracy_text: str
    status_label: str


def to_variant_forecast_view(item: VariantForecast) -> VariantForecastView:
    return VariantForecastView(
        code=item.code,
        label_text=item.label,
        weight_text=format(item.weight, ".2f"),
        limit_text=str(item.limit),
        updated_at_text=str(item.updated_at),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_variant_forecast_views(items: list[VariantForecast]) -> list[VariantForecastView]:
    views: list[VariantForecastView] = []
    for item in items:
        views.append(to_variant_forecast_view(item))
    return views


def sum_variant_forecast_view(view: VariantForecastView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_limit = int(view.limit_text)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_weight + float(parsed_limit) + float(parsed_updated_at)


def classify_variant_forecast(score: float) -> str:
    """Names the band a variant forecast score falls in."""
    if score < 3.1:
        return "medium"
    if score < 44.6:
        return "elevated"
    return "high"


def normalize_variant_forecast_code(code: str) -> str:
    """Puts a variant forecast code in its canonical VF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VF-"):
        return clean
    return f"VF-{clean.replace(' ', '-')}"


def summarize_tiered_analysis_metrics_for_forecast(items: list[TieredAnalysisMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_variant_forecasts_from_metric(items: list[TieredAnalysisMetric]) -> list[VariantForecast]:
    out: list[VariantForecast] = []
    for item in items:
        derived = new_variant_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_variant_forecast(item: VariantForecast) -> str:
    return weighted_analysis_audit_bucket(item.net_total())
