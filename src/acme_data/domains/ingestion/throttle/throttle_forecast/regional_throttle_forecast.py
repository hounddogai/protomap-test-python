"""Regional throttle forecasts: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.group.primary_backfill_baseline import classify_primary_backfill_baseline
from acme_data.domains.ingestion.backfill.group.tiered_backfill_group import TieredBackfillGroup
from acme_data.domains.ingestion.cursor.digest.manual_cursor_digest import ManualCursorDigest
from acme_data.domains.ingestion.cursor.digest.primary_cursor_schedule import primary_cursor_schedule_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalThrottleForecastStatus(StrEnum):
    """Where a regional throttle forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalThrottleForecast:
    """One regional throttle forecast, with what the planners need to act on it."""

    code: str
    name: str
    bytes_scanned: int
    contact_email: str
    feature_name: str
    minimum: float
    reviewer: str
    duration_minutes: int
    capacity: int
    job_id: str
    status: RegionalThrottleForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalThrottleForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalThrottleForecastStatus) -> bool:
        match self.status:
            case RegionalThrottleForecastStatus.DRAFT:
                return next_ == RegionalThrottleForecastStatus.PENDING
            case RegionalThrottleForecastStatus.PENDING:
                return next_ == RegionalThrottleForecastStatus.SUSPENDED or next_ == RegionalThrottleForecastStatus.CLOSED
            case RegionalThrottleForecastStatus.ACTIVE:
                match next_:
                    case RegionalThrottleForecastStatus.SUSPENDED | RegionalThrottleForecastStatus.CLOSED:
                        return True
                return False
            case RegionalThrottleForecastStatus.SUSPENDED:
                return next_ == RegionalThrottleForecastStatus.CLOSED
        return False

    def move_to(self, next_: RegionalThrottleForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional throttle forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional throttle forecast'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.minimum, 2)

    def copy(self) -> RegionalThrottleForecast:
        return RegionalThrottleForecast(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            contact_email=self.contact_email,
            feature_name=self.feature_name,
            minimum=self.minimum,
            reviewer=self.reviewer,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_throttle_forecast(code: str, name: str) -> RegionalThrottleForecast:
    """Starts a regional throttle forecast in status draft."""
    return RegionalThrottleForecast(
        code=code,
        name=name,
        bytes_scanned=0,
        contact_email="",
        feature_name="",
        minimum=0.0,
        reviewer="",
        duration_minutes=0,
        capacity=0,
        job_id="",
        status=RegionalThrottleForecastStatus.DRAFT,
    )


class RegionalThrottleForecastRule(Protocol):
    """A rule a regional throttle forecast must pass. Check returns its problems, or none."""

    def check(self, item: RegionalThrottleForecast) -> list[str]: ...


@dataclass
class RegionalThrottleForecastFeatureNameLengthRule:
    max_length: int

    def check(self, item: RegionalThrottleForecast) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalThrottleForecastRequiredNameRule:
    message: str

    def check(self, item: RegionalThrottleForecast) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalThrottleForecastRequiredCodeRule:
    message: str

    def check(self, item: RegionalThrottleForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalThrottleForecastValidator:
    """Runs every rule of a regional throttle forecast."""

    rules: list[RegionalThrottleForecastRule]

    def validate(self, item: RegionalThrottleForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalThrottleForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalThrottleForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_throttle_forecast_validator() -> RegionalThrottleForecastValidator:
    return RegionalThrottleForecastValidator(
        rules=[RegionalThrottleForecastFeatureNameLengthRule(max_length=64), RegionalThrottleForecastRequiredNameRule(message="regional throttle forecast needs a value"), RegionalThrottleForecastRequiredCodeRule(message="regional throttle forecast needs a value")],
    )


class RegionalThrottleForecastAdjuster(Protocol):
    """One step of the regional throttle forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalThrottleForecast, value: float) -> float: ...


@dataclass
class RegionalThrottleForecastDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: RegionalThrottleForecast, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class RoundingRegionalThrottleForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalThrottleForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalThrottleForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalThrottleForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalThrottleForecastEngine:
    """Runs the regional throttle forecast steps in order and keeps a trace of each."""

    steps: list[RegionalThrottleForecastAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalThrottleForecast) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalThrottleForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_throttle_forecast_engine() -> RegionalThrottleForecastEngine:
    return RegionalThrottleForecastEngine(
        steps=[RegionalThrottleForecastDurationMinutesOffsetAdjuster(weight=1.21), RoundingRegionalThrottleForecastAdjuster(step=0.25), PercentRegionalThrottleForecastAdjuster(percent=5.8)],
        trace=[],
        floor=0.1,
        ceiling=43682.3,
    )


@dataclass
class RegionalThrottleForecastView:
    """How screens and exports show a regional throttle forecast."""

    code_text: str
    name: str
    bytes_scanned: str
    contact_email_text: str
    feature_name: str
    minimum: str
    reviewer: str
    duration_minutes_text: str
    capacity: str
    job_id: str
    status_label: str


def to_regional_throttle_forecast_view(item: RegionalThrottleForecast) -> RegionalThrottleForecastView:
    return RegionalThrottleForecastView(
        code_text=item.code,
        name=truncate(item.name, 40),
        bytes_scanned=str(item.bytes_scanned),
        contact_email_text=item.contact_email,
        feature_name=item.feature_name,
        minimum=format(item.minimum, ".2f"),
        reviewer=truncate(item.reviewer, 120),
        duration_minutes_text=str(item.duration_minutes),
        capacity=str(item.capacity),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_throttle_forecast_views(
    items: list[RegionalThrottleForecast],
) -> list[RegionalThrottleForecastView]:
    views: list[RegionalThrottleForecastView] = []
    for item in items:
        views.append(to_regional_throttle_forecast_view(item))
    return views


def sum_regional_throttle_forecast_view(view: RegionalThrottleForecastView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_minimum = float(view.minimum)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_bytes_scanned) + parsed_minimum + float(parsed_duration_minutes)


@dataclass
class RegionalThrottleForecastReport:
    """Totals of regional throttle forecasts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_regional_throttle_forecast_report(
    title: str,
    items: list[RegionalThrottleForecast],
    clock: Clock,
) -> RegionalThrottleForecastReport:
    groups: dict[str, list[RegionalThrottleForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalThrottleForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return RegionalThrottleForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_throttle_forecast_code(code: str) -> str:
    """Puts a regional throttle forecast code in its canonical RTF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTF-"):
        return clean
    return f"RTF-{clean.replace(' ', '-')}"


def regional_throttle_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74414.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74414.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_throttle_forecast_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_manual_cursor_digests_for_forecast(items: list[ManualCursorDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_regional_throttle_forecasts_from_digest(
    items: list[ManualCursorDigest],
) -> list[RegionalThrottleForecast]:
    out: list[RegionalThrottleForecast] = []
    for item in items:
        derived = new_regional_throttle_forecast(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_regional_throttle_forecast(item: RegionalThrottleForecast) -> str:
    return primary_cursor_schedule_bucket(item.effective_exposure())


def summarize_tiered_backfill_groups_for_forecast(items: list[TieredBackfillGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_regional_throttle_forecasts_from_group(
    items: list[TieredBackfillGroup],
) -> list[RegionalThrottleForecast]:
    out: list[RegionalThrottleForecast] = []
    for item in items:
        derived = new_regional_throttle_forecast(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_regional_throttle_forecast(item: RegionalThrottleForecast) -> str:
    return classify_primary_backfill_baseline(item.effective_exposure())
