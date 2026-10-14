"""Quarantine forecasts: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_manifest.global_check_run_manifest import GlobalCheckRunManifest
from acme_data.domains.quality.check_run.run_manifest.seasonal_check_run_plan import (
    normalize_seasonal_check_run_plan_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineForecastStatus(StrEnum):
    """Where a quarantine forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QuarantineForecast:
    """A quarantine forecast. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    version: int
    segment: str
    ceiling: float
    label: str
    job_id: str
    watermark: int
    status: QuarantineForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QuarantineForecastStatus) -> bool:
        match self.status:
            case QuarantineForecastStatus.PROPOSED:
                match next_:
                    case QuarantineForecastStatus.REJECTED | QuarantineForecastStatus.WITHDRAWN:
                        return True
                return False
            case QuarantineForecastStatus.APPROVED:
                match next_:
                    case QuarantineForecastStatus.REJECTED | QuarantineForecastStatus.WITHDRAWN:
                        return True
                return False
            case QuarantineForecastStatus.REJECTED:
                match next_:
                    case QuarantineForecastStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_exposure(self) -> float:
        return round(float(self.version) * float(self.watermark), 2)

    def copy(self) -> QuarantineForecast:
        return QuarantineForecast(
            code=self.code,
            name=self.name,
            approved=self.approved,
            version=self.version,
            segment=self.segment,
            ceiling=self.ceiling,
            label=self.label,
            job_id=self.job_id,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_quarantine_forecast(code: str, name: str) -> QuarantineForecast:
    """Starts a quarantine forecast in status proposed."""
    return QuarantineForecast(
        code=code,
        name=name,
        approved=False,
        version=0,
        segment="",
        ceiling=0.0,
        label="",
        job_id="",
        watermark=0,
        status=QuarantineForecastStatus.PROPOSED,
    )


class QuarantineForecastRule(Protocol):
    """A rule a quarantine forecast must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineForecast) -> list[str]: ...


@dataclass
class QuarantineForecastCodePrefixRule:
    prefix: str

    def check(self, item: QuarantineForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QuarantineForecastRequiredCodeRule:
    message: str

    def check(self, item: QuarantineForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineForecastApprovedGuardRule:
    limit: int

    def check(self, item: QuarantineForecast) -> list[str]:
        if item.approved and item.version > self.limit:
            return [f"version {item.version} exceeds {self.limit} while approved"]
        return []


@dataclass
class QuarantineForecastValidator:
    """Runs every rule of a quarantine forecast."""

    rules: list[QuarantineForecastRule]

    def validate(self, item: QuarantineForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QuarantineForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_forecast_validator() -> QuarantineForecastValidator:
    return QuarantineForecastValidator(
        rules=[QuarantineForecastCodePrefixRule(prefix="OPS"), QuarantineForecastRequiredCodeRule(message="quarantine forecast needs a value"), QuarantineForecastApprovedGuardRule(limit=86400)],
    )


@dataclass
class QuarantineForecastView:
    """How screens and exports show a quarantine forecast."""

    code_text: str
    name: str
    approved: str
    version: str
    segment_text: str
    ceiling: str
    label: str
    job_id: str
    watermark: str
    status_label: str


def to_quarantine_forecast_view(item: QuarantineForecast) -> QuarantineForecastView:
    return QuarantineForecastView(
        code_text=item.code,
        name=truncate(item.name, 80),
        approved=f"{item.approved}",
        version=str(item.version),
        segment_text=item.segment,
        ceiling=format(item.ceiling, ".2f"),
        label=truncate(item.label, 80),
        job_id=item.job_id,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_forecast_views(items: list[QuarantineForecast]) -> list[QuarantineForecastView]:
    views: list[QuarantineForecastView] = []
    for item in items:
        views.append(to_quarantine_forecast_view(item))
    return views


def sum_quarantine_forecast_view(view: QuarantineForecastView) -> float:
    parsed_version = int(view.version)
    parsed_ceiling = float(view.ceiling)
    parsed_watermark = int(view.watermark)
    return float(parsed_version) + parsed_ceiling + float(parsed_watermark)


@dataclass
class QuarantineForecastReport:
    """Totals of quarantine forecasts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_quarantine_forecast_report(
    title: str,
    items: list[QuarantineForecast],
    clock: Clock,
) -> QuarantineForecastReport:
    groups: dict[str, list[QuarantineForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[QuarantineForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return QuarantineForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def quarantine_forecast_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def quarantine_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_check_run_manifests_for_forecast(items: list[GlobalCheckRunManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_quarantine_forecasts_from_manifest(items: list[GlobalCheckRunManifest]) -> list[QuarantineForecast]:
    out: list[QuarantineForecast] = []
    for item in items:
        derived = new_quarantine_forecast(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_quarantine_forecast(item: QuarantineForecast) -> str:
    return normalize_seasonal_check_run_plan_code(item.code)
