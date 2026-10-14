"""Fallback rule set forecasts: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.ledger.default_profile_ledger import classify_default_profile_ledger
from acme_data.domains.quality.profile.ledger.legacy_profile_record import LegacyProfileRecord
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class FallbackRuleSetForecastStatus(StrEnum):
    """Where a fallback rule set forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackRuleSetForecast:
    """A fallback rule set forecast. Its code is unique within a tenant."""

    code: str
    title: str
    retries: int
    external_ref: str
    duration_minutes: int
    category: str
    status: FallbackRuleSetForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackRuleSetForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackRuleSetForecastStatus) -> bool:
        match self.status:
            case FallbackRuleSetForecastStatus.PLANNED:
                match next_:
                    case FallbackRuleSetForecastStatus.SCHEDULED | FallbackRuleSetForecastStatus.CANCELLED:
                        return True
                return False
            case FallbackRuleSetForecastStatus.SCHEDULED:
                return next_ == FallbackRuleSetForecastStatus.CANCELLED
            case FallbackRuleSetForecastStatus.IN_PROGRESS:
                match next_:
                    case FallbackRuleSetForecastStatus.COMPLETED | FallbackRuleSetForecastStatus.CANCELLED:
                        return True
                return False
            case FallbackRuleSetForecastStatus.COMPLETED:
                return next_ == FallbackRuleSetForecastStatus.CANCELLED
        return False

    def move_to(self, next_: FallbackRuleSetForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback rule set forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback rule set forecast'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.retries) - float(self.duration_minutes), 2)

    def copy(self) -> FallbackRuleSetForecast:
        return FallbackRuleSetForecast(
            code=self.code,
            title=self.title,
            retries=self.retries,
            external_ref=self.external_ref,
            duration_minutes=self.duration_minutes,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_fallback_rule_set_forecast(code: str, title: str) -> FallbackRuleSetForecast:
    """Starts a fallback rule set forecast in status planned."""
    return FallbackRuleSetForecast(
        code=code,
        title=title,
        retries=0,
        external_ref="",
        duration_minutes=0,
        category="",
        status=FallbackRuleSetForecastStatus.PLANNED,
    )


class FallbackRuleSetForecastModifier(Protocol):
    """One step of the fallback rule set forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackRuleSetForecast, value: float) -> float: ...


@dataclass
class FallbackRuleSetForecastRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: FallbackRuleSetForecast, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class CategoryFallbackRuleSetForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: FallbackRuleSetForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapFallbackRuleSetForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackRuleSetForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedFallbackRuleSetForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackRuleSetForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackRuleSetForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackRuleSetForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackRuleSetForecastEngine:
    """Runs the fallback rule set forecast steps in order and keeps a trace of each."""

    steps: list[FallbackRuleSetForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackRuleSetForecast) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackRuleSetForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_rule_set_forecast_engine(flags: Registry) -> FallbackRuleSetForecastEngine:
    return FallbackRuleSetForecastEngine(
        steps=[FallbackRuleSetForecastRetriesOffsetAdjuster(weight=0.94), CategoryFallbackRuleSetForecastAdjuster(factors={"central": 1.1, "east": 0.99, "online": 1.29}), CapFallbackRuleSetForecastAdjuster(cap=3895.0), FlaggedFallbackRuleSetForecastAdjuster(flags=flags, flag="fallback-rule-set-forecast-fallback", percent=8.0), RoundingFallbackRuleSetForecastAdjuster(step=0.05)],
        trace=[],
        floor=3.0,
        ceiling=60623.2,
    )


@dataclass
class FallbackRuleSetForecastView:
    """How screens and exports show a fallback rule set forecast."""

    code: str
    title: str
    retries_text: str
    external_ref_text: str
    duration_minutes: str
    category_text: str
    status_label: str


def to_fallback_rule_set_forecast_view(item: FallbackRuleSetForecast) -> FallbackRuleSetForecastView:
    return FallbackRuleSetForecastView(
        code=truncate(item.code, 64),
        title=item.title,
        retries_text=str(item.retries),
        external_ref_text=item.external_ref,
        duration_minutes=str(item.duration_minutes),
        category_text=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_rule_set_forecast_views(items: list[FallbackRuleSetForecast]) -> list[FallbackRuleSetForecastView]:
    views: list[FallbackRuleSetForecastView] = []
    for item in items:
        views.append(to_fallback_rule_set_forecast_view(item))
    return views


def sum_fallback_rule_set_forecast_view(view: FallbackRuleSetForecastView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_retries) + float(parsed_duration_minutes)


def fallback_rule_set_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_fallback_rule_set_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def fallback_rule_set_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_legacy_profile_records_for_forecast(items: list[LegacyProfileRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_fallback_rule_set_forecasts_from_record(
    items: list[LegacyProfileRecord],
) -> list[FallbackRuleSetForecast]:
    out: list[FallbackRuleSetForecast] = []
    for item in items:
        derived = new_fallback_rule_set_forecast(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_fallback_rule_set_forecast(item: FallbackRuleSetForecast) -> str:
    return classify_default_profile_ledger(item.net_total())
