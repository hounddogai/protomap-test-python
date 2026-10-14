"""Legacy tag policy forecasts: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class LegacyTagPolicyForecastStatus(StrEnum):
    """Where a legacy tag policy forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyTagPolicyForecast:
    """A legacy tag policy forecast as the tag policy team keeps it."""

    code: str
    label: str
    model_id: str
    pinned: bool
    window_days: int
    limit: int
    segment: str
    contact_email: str
    bytes_scanned: int
    ceiling: float
    freshness_hours: int
    status: LegacyTagPolicyForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTagPolicyForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyTagPolicyForecastStatus) -> bool:
        match self.status:
            case LegacyTagPolicyForecastStatus.PLANNED:
                return next_ == LegacyTagPolicyForecastStatus.IN_PROGRESS
            case LegacyTagPolicyForecastStatus.SCHEDULED:
                return next_ == LegacyTagPolicyForecastStatus.COMPLETED or next_ == LegacyTagPolicyForecastStatus.CANCELLED
            case LegacyTagPolicyForecastStatus.IN_PROGRESS:
                match next_:
                    case LegacyTagPolicyForecastStatus.CANCELLED:
                        return True
                return False
            case LegacyTagPolicyForecastStatus.COMPLETED:
                return next_ == LegacyTagPolicyForecastStatus.CANCELLED
        return False

    def move_to(self, next_: LegacyTagPolicyForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy tag policy forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy tag policy forecast'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.bytes_scanned) + float(self.freshness_hours), 2)

    def copy(self) -> LegacyTagPolicyForecast:
        return LegacyTagPolicyForecast(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            pinned=self.pinned,
            window_days=self.window_days,
            limit=self.limit,
            segment=self.segment,
            contact_email=self.contact_email,
            bytes_scanned=self.bytes_scanned,
            ceiling=self.ceiling,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_tag_policy_forecast(code: str, label: str) -> LegacyTagPolicyForecast:
    """Starts a legacy tag policy forecast in status planned."""
    return LegacyTagPolicyForecast(
        code=code,
        label=label,
        model_id="",
        pinned=False,
        window_days=0,
        limit=0,
        segment="",
        contact_email="",
        bytes_scanned=0,
        ceiling=0.0,
        freshness_hours=0,
        status=LegacyTagPolicyForecastStatus.PLANNED,
    )


class LegacyTagPolicyForecastModifier(Protocol):
    """One step of the legacy tag policy forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTagPolicyForecast, value: float) -> float: ...


@dataclass
class SegmentLegacyTagPolicyForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LegacyTagPolicyForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLegacyTagPolicyForecastAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyTagPolicyForecast, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyTagPolicyForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyTagPolicyForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyTagPolicyForecastFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: LegacyTagPolicyForecast, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class LegacyTagPolicyForecastEngine:
    """Runs the legacy tag policy forecast steps in order and keeps a trace of each."""

    steps: list[LegacyTagPolicyForecastModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyTagPolicyForecast) -> float:
        current = item.weighted_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyTagPolicyForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_tag_policy_forecast_engine(flags: Registry) -> LegacyTagPolicyForecastEngine:
    return LegacyTagPolicyForecastEngine(
        steps=[SegmentLegacyTagPolicyForecastAdjuster(factors={"east": 0.85, "retail": 0.72, "south": 1.16}), FlaggedLegacyTagPolicyForecastAdjuster(flags=flags, flag="legacy-tag-policy-forecast-regional", percent=-8.0), CapLegacyTagPolicyForecastAdjuster(cap=34407.0), LegacyTagPolicyForecastFreshnessHoursOffsetAdjuster(weight=1.94)],
        trace=[],
        floor=4.3,
        ceiling=51625.7,
    )


@dataclass
class LegacyTagPolicyForecastView:
    """How screens and exports show a legacy tag policy forecast."""

    code: str
    label: str
    model_id: str
    pinned: str
    window_days_text: str
    limit: str
    segment_text: str
    contact_email_text: str
    bytes_scanned: str
    ceiling: str
    freshness_hours: str
    status_label: str


def to_legacy_tag_policy_forecast_view(item: LegacyTagPolicyForecast) -> LegacyTagPolicyForecastView:
    return LegacyTagPolicyForecastView(
        code=item.code,
        label=truncate(item.label, 80),
        model_id=item.model_id,
        pinned=f"{item.pinned}",
        window_days_text=str(item.window_days),
        limit=str(item.limit),
        segment_text=item.segment,
        contact_email_text=item.contact_email,
        bytes_scanned=str(item.bytes_scanned),
        ceiling=format(item.ceiling, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_tag_policy_forecast_views(items: list[LegacyTagPolicyForecast]) -> list[LegacyTagPolicyForecastView]:
    views: list[LegacyTagPolicyForecastView] = []
    for item in items:
        views.append(to_legacy_tag_policy_forecast_view(item))
    return views


def sum_legacy_tag_policy_forecast_view(view: LegacyTagPolicyForecastView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_limit = int(view.limit)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_window_days) + float(parsed_limit) + float(parsed_bytes_scanned)


def merge_legacy_tag_policy_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_tag_policy_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
