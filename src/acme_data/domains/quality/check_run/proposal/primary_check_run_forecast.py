"""Primary check run forecasts: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.schedule.quarantine_batch import QuarantineBatch, quarantine_batch_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryCheckRunForecastStatus(StrEnum):
    """Where a primary check run forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryCheckRunForecast:
    """The record of a primary check run forecast and its current status."""

    code: str
    title: str
    timezone: str
    revision: int
    retries: int
    discount: float
    updated_at: int
    maximum: float
    status: PrimaryCheckRunForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCheckRunForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCheckRunForecastStatus) -> bool:
        match self.status:
            case PrimaryCheckRunForecastStatus.REQUESTED:
                match next_:
                    case PrimaryCheckRunForecastStatus.REVOKED | PrimaryCheckRunForecastStatus.EXPIRED:
                        return True
                return False
            case PrimaryCheckRunForecastStatus.GRANTED:
                match next_:
                    case PrimaryCheckRunForecastStatus.REVOKED:
                        return True
                return False
            case PrimaryCheckRunForecastStatus.REVOKED:
                match next_:
                    case PrimaryCheckRunForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCheckRunForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary check run forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.retries) * self.discount, 2)

    def copy(self) -> PrimaryCheckRunForecast:
        return PrimaryCheckRunForecast(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            revision=self.revision,
            retries=self.retries,
            discount=self.discount,
            updated_at=self.updated_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_check_run_forecast(code: str, title: str) -> PrimaryCheckRunForecast:
    """Starts a primary check run forecast in status requested."""
    return PrimaryCheckRunForecast(
        code=code,
        title=title,
        timezone="",
        revision=0,
        retries=0,
        discount=0.0,
        updated_at=0,
        maximum=0.0,
        status=PrimaryCheckRunForecastStatus.REQUESTED,
    )


class PrimaryCheckRunForecastRule(Protocol):
    """A rule a primary check run forecast must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCheckRunForecast) -> list[str]: ...


@dataclass
class PrimaryCheckRunForecastRequiredTitleRule:
    message: str

    def check(self, item: PrimaryCheckRunForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunForecastRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCheckRunForecast) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryCheckRunForecastUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCheckRunForecast) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryCheckRunForecastRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCheckRunForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCheckRunForecastAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: PrimaryCheckRunForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is stale"]
        return []


@dataclass
class PrimaryCheckRunForecastDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCheckRunForecast) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryCheckRunForecastValidator:
    """Runs every rule of a primary check run forecast."""

    rules: list[PrimaryCheckRunForecastRule]

    def validate(self, item: PrimaryCheckRunForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCheckRunForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCheckRunForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_check_run_forecast_validator() -> PrimaryCheckRunForecastValidator:
    return PrimaryCheckRunForecastValidator(
        rules=[PrimaryCheckRunForecastRequiredTitleRule(message="primary check run forecast needs an entry"), PrimaryCheckRunForecastRetriesRangeRule(min=1000, max=1000), PrimaryCheckRunForecastUpdatedAtRangeRule(min=64, max=255), PrimaryCheckRunForecastRequiredCodeRule(message="primary check run forecast needs this field"), PrimaryCheckRunForecastAllowedTimezoneRule(allowed=["tiered", "default"]), PrimaryCheckRunForecastDiscountRangeRule(min=4.7, max=3195.0)],
    )


@dataclass
class PrimaryCheckRunForecastReport:
    """Totals of primary check run forecasts by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_check_run_forecast_report(
    title: str,
    items: list[PrimaryCheckRunForecast],
    clock: Clock,
) -> PrimaryCheckRunForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryCheckRunForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_check_run_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_check_run_forecast_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_quarantine_batches_for_forecast(items: list[QuarantineBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_primary_check_run_forecasts_from_batch(items: list[QuarantineBatch]) -> list[PrimaryCheckRunForecast]:
    out: list[PrimaryCheckRunForecast] = []
    for item in items:
        derived = new_primary_check_run_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_primary_check_run_forecast(item: PrimaryCheckRunForecast) -> str:
    return quarantine_batch_bucket(item.adjusted_load())
