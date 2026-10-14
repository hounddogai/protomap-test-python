"""Scheduled mapping metrics: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledMappingMetricStatus(StrEnum):
    """Where a scheduled mapping metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledMappingMetric:
    """A scheduled mapping metric as the mapping team keeps it."""

    code: str
    label: str
    schema_version: int
    created_at: int
    phone: str
    window_days: int
    feature_name: str
    column: str
    updated_at: int
    status: ScheduledMappingMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMappingMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMappingMetricStatus) -> bool:
        match self.status:
            case ScheduledMappingMetricStatus.OPEN:
                match next_:
                    case ScheduledMappingMetricStatus.RESOLVED | ScheduledMappingMetricStatus.ARCHIVED:
                        return True
                return False
            case ScheduledMappingMetricStatus.IN_REVIEW:
                match next_:
                    case ScheduledMappingMetricStatus.ARCHIVED:
                        return True
                return False
            case ScheduledMappingMetricStatus.RESOLVED:
                match next_:
                    case ScheduledMappingMetricStatus.ARCHIVED:
                        return True
                return False
            case ScheduledMappingMetricStatus.REOPENED:
                match next_:
                    case ScheduledMappingMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledMappingMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled mapping metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(float(self.schema_version) * float(self.updated_at), 2)

    def copy(self) -> ScheduledMappingMetric:
        return ScheduledMappingMetric(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            created_at=self.created_at,
            phone=self.phone,
            window_days=self.window_days,
            feature_name=self.feature_name,
            column=self.column,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_mapping_metric(code: str, label: str) -> ScheduledMappingMetric:
    """Starts a scheduled mapping metric in status open."""
    return ScheduledMappingMetric(
        code=code,
        label=label,
        schema_version=0,
        created_at=0,
        phone="",
        window_days=0,
        feature_name="",
        column="",
        updated_at=0,
        status=ScheduledMappingMetricStatus.OPEN,
    )


class ScheduledMappingMetricRule(Protocol):
    """A rule a scheduled mapping metric must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMappingMetric) -> list[str]: ...


@dataclass
class ScheduledMappingMetricSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMappingMetric) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMappingMetricRequiredPhoneRule:
    message: str

    def check(self, item: ScheduledMappingMetric) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingMetricRequiredLabelRule:
    message: str

    def check(self, item: ScheduledMappingMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMappingMetricValidator:
    """Runs every rule of a scheduled mapping metric."""

    rules: list[ScheduledMappingMetricRule]

    def validate(self, item: ScheduledMappingMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledMappingMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMappingMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_mapping_metric_validator() -> ScheduledMappingMetricValidator:
    return ScheduledMappingMetricValidator(
        rules=[ScheduledMappingMetricSchemaVersionRangeRule(min=3600, max=86400), ScheduledMappingMetricRequiredPhoneRule(message="scheduled mapping metric needs an entry"), ScheduledMappingMetricRequiredLabelRule(message="scheduled mapping metric needs a value")],
    )


@dataclass
class ScheduledMappingMetricView:
    """How screens and exports show a scheduled mapping metric."""

    code: str
    label: str
    schema_version: str
    created_at: str
    phone: str
    window_days: str
    feature_name: str
    column: str
    updated_at: str
    status_label: str


def to_scheduled_mapping_metric_view(item: ScheduledMappingMetric) -> ScheduledMappingMetricView:
    return ScheduledMappingMetricView(
        code=item.code,
        label=item.label,
        schema_version=str(item.schema_version),
        created_at=str(item.created_at),
        phone=item.phone,
        window_days=str(item.window_days),
        feature_name=item.feature_name,
        column=item.column,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_mapping_metric_views(items: list[ScheduledMappingMetric]) -> list[ScheduledMappingMetricView]:
    views: list[ScheduledMappingMetricView] = []
    for item in items:
        views.append(to_scheduled_mapping_metric_view(item))
    return views


def sum_scheduled_mapping_metric_view(view: ScheduledMappingMetricView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_created_at = int(view.created_at)
    parsed_window_days = int(view.window_days)
    return float(parsed_schema_version) + float(parsed_created_at) + float(parsed_window_days)


@dataclass
class ScheduledMappingMetricReport:
    """Totals of scheduled mapping metrics by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_mapping_metric_report(
    title: str,
    items: list[ScheduledMappingMetric],
    clock: Clock,
) -> ScheduledMappingMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledMappingMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_mapping_metric(score: float) -> str:
    """Names the band a scheduled mapping metric score falls in."""
    if score < 2.5:
        return "medium"
    if score < 27.3:
        return "high"
    if score < 35.3:
        return "low"
    return "minimal"


def normalize_scheduled_mapping_metric_code(code: str) -> str:
    """Puts a scheduled mapping metric code in its canonical SMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMM-"):
        return clean
    return f"SMM-{clean.replace(' ', '-')}"


def scheduled_mapping_metric_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
