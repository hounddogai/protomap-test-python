"""Pending check run forecasts: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PendingCheckRunForecastStatus(StrEnum):
    """Where a pending check run forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingCheckRunForecast:
    """A pending check run forecast. Its code is unique within a tenant."""

    code: str
    title: str
    segment: str
    created_at: int
    ratio: float
    archived: bool
    window_days: int
    ends_at: int
    timezone: str
    status: PendingCheckRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCheckRunForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingCheckRunForecastStatus) -> bool:
        match self.status:
            case PendingCheckRunForecastStatus.OPEN:
                match next_:
                    case PendingCheckRunForecastStatus.RESOLVED | PendingCheckRunForecastStatus.REOPENED:
                        return True
                return False
            case PendingCheckRunForecastStatus.IN_REVIEW:
                return next_ == PendingCheckRunForecastStatus.REOPENED or next_ == PendingCheckRunForecastStatus.ARCHIVED
            case PendingCheckRunForecastStatus.RESOLVED:
                match next_:
                    case PendingCheckRunForecastStatus.ARCHIVED:
                        return True
                return False
            case PendingCheckRunForecastStatus.REOPENED:
                return next_ == PendingCheckRunForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingCheckRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending check run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.created_at) + float(self.window_days), 2)

    def copy(self) -> PendingCheckRunForecast:
        return PendingCheckRunForecast(
            code=self.code,
            title=self.title,
            segment=self.segment,
            created_at=self.created_at,
            ratio=self.ratio,
            archived=self.archived,
            window_days=self.window_days,
            ends_at=self.ends_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_pending_check_run_forecast(code: str, title: str) -> PendingCheckRunForecast:
    """Starts a pending check run forecast in status open."""
    return PendingCheckRunForecast(
        code=code,
        title=title,
        segment="",
        created_at=0,
        ratio=0.0,
        archived=False,
        window_days=0,
        ends_at=0,
        timezone="",
        status=PendingCheckRunForecastStatus.OPEN,
    )


class PendingCheckRunForecastRule(Protocol):
    """A rule a pending check run forecast must pass. Check returns its problems, or none."""

    def check(self, item: PendingCheckRunForecast) -> list[str]: ...


@dataclass
class PendingCheckRunForecastSegmentLengthRule:
    max_length: int

    def check(self, item: PendingCheckRunForecast) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCheckRunForecastRequiredCodeRule:
    message: str

    def check(self, item: PendingCheckRunForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCheckRunForecastRequiredSegmentRule:
    message: str

    def check(self, item: PendingCheckRunForecast) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCheckRunForecastWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingCheckRunForecast) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCheckRunForecastRequiredTimezoneRule:
    message: str

    def check(self, item: PendingCheckRunForecast) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingCheckRunForecastValidator:
    """Runs every rule of a pending check run forecast."""

    rules: list[PendingCheckRunForecastRule]

    def validate(self, item: PendingCheckRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingCheckRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCheckRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_check_run_forecast_validator() -> PendingCheckRunForecastValidator:
    return PendingCheckRunForecastValidator(
        rules=[PendingCheckRunForecastSegmentLengthRule(max_length=32), PendingCheckRunForecastRequiredCodeRule(message="pending check run forecast needs a value"), PendingCheckRunForecastRequiredSegmentRule(message="pending check run forecast needs a value"), PendingCheckRunForecastWindowDaysRangeRule(min=32, max=255), PendingCheckRunForecastRequiredTimezoneRule(message="pending check run forecast needs this field")],
    )


@dataclass
class PendingCheckRunForecastView:
    """How screens and exports show a pending check run forecast."""

    code: str
    title_text: str
    segment: str
    created_at_text: str
    ratio: str
    archived: str
    window_days: str
    ends_at: str
    timezone: str
    status_label: str


def to_pending_check_run_forecast_view(item: PendingCheckRunForecast) -> PendingCheckRunForecastView:
    return PendingCheckRunForecastView(
        code=item.code,
        title_text=item.title,
        segment=item.segment,
        created_at_text=str(item.created_at),
        ratio=format(item.ratio, ".2f"),
        archived=f"{item.archived}",
        window_days=str(item.window_days),
        ends_at=str(item.ends_at),
        timezone=truncate(item.timezone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_pending_check_run_forecast_views(items: list[PendingCheckRunForecast]) -> list[PendingCheckRunForecastView]:
    views: list[PendingCheckRunForecastView] = []
    for item in items:
        views.append(to_pending_check_run_forecast_view(item))
    return views


def sum_pending_check_run_forecast_view(view: PendingCheckRunForecastView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_ratio = float(view.ratio)
    parsed_window_days = int(view.window_days)
    return float(parsed_created_at) + parsed_ratio + float(parsed_window_days)


def pending_check_run_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_check_run_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
