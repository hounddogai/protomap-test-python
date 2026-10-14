"""Lenient consent forecasts: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.scheduled_audit_review.adaptive_audit_manifest import (
    adaptive_audit_manifest_bucket,
)
from acme_data.domains.governance.audit.scheduled_audit_review.primary_audit_milestone import PrimaryAuditMilestone
from acme_data.domains.governance.retention.retention_rule.lenient_retention_metric import LenientRetentionMetric
from acme_data.domains.governance.retention.retention_rule.regional_retention_rollup import (
    classify_regional_retention_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientConsentForecastStatus(StrEnum):
    """Where a lenient consent forecast is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientConsentForecast:
    """One lenient consent forecast, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    threshold: float
    cost: float
    quantity: int
    job_id: str
    window_days: int
    source: str
    status: LenientConsentForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConsentForecastStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientConsentForecastStatus) -> bool:
        match self.status:
            case LenientConsentForecastStatus.OPEN:
                match next_:
                    case LenientConsentForecastStatus.IN_REVIEW:
                        return True
                return False
            case LenientConsentForecastStatus.IN_REVIEW:
                return next_ == LenientConsentForecastStatus.RESOLVED
            case LenientConsentForecastStatus.RESOLVED:
                return next_ == LenientConsentForecastStatus.ARCHIVED
            case LenientConsentForecastStatus.REOPENED:
                return next_ == LenientConsentForecastStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientConsentForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient consent forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(float(self.quantity) - self.threshold, 2)

    def copy(self) -> LenientConsentForecast:
        return LenientConsentForecast(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            threshold=self.threshold,
            cost=self.cost,
            quantity=self.quantity,
            job_id=self.job_id,
            window_days=self.window_days,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_consent_forecast(code: str, title: str) -> LenientConsentForecast:
    """Starts a lenient consent forecast in status open."""
    return LenientConsentForecast(
        code=code,
        title=title,
        reviewer="",
        threshold=0.0,
        cost=0.0,
        quantity=0,
        job_id="",
        window_days=0,
        source="",
        status=LenientConsentForecastStatus.OPEN,
    )


class LenientConsentForecastRule(Protocol):
    """A rule a lenient consent forecast must pass. Check returns its problems, or none."""

    def check(self, item: LenientConsentForecast) -> list[str]: ...


@dataclass
class LenientConsentForecastJobIdLengthRule:
    max_length: int

    def check(self, item: LenientConsentForecast) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConsentForecastCostRangeRule:
    min: float
    max: float

    def check(self, item: LenientConsentForecast) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LenientConsentForecastRequiredTitleRule:
    message: str

    def check(self, item: LenientConsentForecast) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConsentForecastCodePrefixRule:
    prefix: str

    def check(self, item: LenientConsentForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientConsentForecastThresholdRangeRule:
    min: float
    max: float

    def check(self, item: LenientConsentForecast) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientConsentForecastValidator:
    """Runs every rule of a lenient consent forecast."""

    rules: list[LenientConsentForecastRule]

    def validate(self, item: LenientConsentForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientConsentForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConsentForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_consent_forecast_validator() -> LenientConsentForecastValidator:
    return LenientConsentForecastValidator(
        rules=[LenientConsentForecastJobIdLengthRule(max_length=80), LenientConsentForecastCostRangeRule(min=1.7, max=3676.3), LenientConsentForecastRequiredTitleRule(message="lenient consent forecast needs an entry"), LenientConsentForecastCodePrefixRule(prefix="REF"), LenientConsentForecastThresholdRangeRule(min=6.1, max=3982.6)],
    )


@dataclass
class LenientConsentForecastView:
    """How screens and exports show a lenient consent forecast."""

    code: str
    title: str
    reviewer: str
    threshold: str
    cost_text: str
    quantity: str
    job_id_text: str
    window_days: str
    source: str
    status_label: str


def to_lenient_consent_forecast_view(item: LenientConsentForecast) -> LenientConsentForecastView:
    return LenientConsentForecastView(
        code=item.code,
        title=truncate(item.title, 64),
        reviewer=item.reviewer,
        threshold=format(item.threshold, ".2f"),
        cost_text=format(item.cost, ".2f"),
        quantity=str(item.quantity),
        job_id_text=item.job_id,
        window_days=str(item.window_days),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_consent_forecast_views(items: list[LenientConsentForecast]) -> list[LenientConsentForecastView]:
    views: list[LenientConsentForecastView] = []
    for item in items:
        views.append(to_lenient_consent_forecast_view(item))
    return views


def sum_lenient_consent_forecast_view(view: LenientConsentForecastView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_cost = float(view.cost_text)
    parsed_quantity = int(view.quantity)
    return parsed_threshold + parsed_cost + float(parsed_quantity)


@dataclass
class LenientConsentForecastReport:
    """Totals of lenient consent forecasts by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_lenient_consent_forecast_report(
    title: str,
    items: list[LenientConsentForecast],
    clock: Clock,
) -> LenientConsentForecastReport:
    groups: dict[str, list[LenientConsentForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientConsentForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return LenientConsentForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_consent_forecast_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_lenient_consent_forecast(score: float) -> str:
    """Names the band a lenient consent forecast score falls in."""
    if score < 4.3:
        return "watch"
    if score < 5.2:
        return "critical"
    if score < 69.8:
        return "elevated"
    if score < 92.7:
        return "high"
    return "ok"


def summarize_primary_audit_milestones_for_forecast(items: list[PrimaryAuditMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_lenient_consent_forecasts_from_milestone(
    items: list[PrimaryAuditMilestone],
) -> list[LenientConsentForecast]:
    out: list[LenientConsentForecast] = []
    for item in items:
        derived = new_lenient_consent_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_lenient_consent_forecast(item: LenientConsentForecast) -> str:
    return adaptive_audit_manifest_bucket(item.effective_value())


def summarize_lenient_retention_metrics_for_forecast(items: list[LenientRetentionMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_lenient_consent_forecasts_from_metric(
    items: list[LenientRetentionMetric],
) -> list[LenientConsentForecast]:
    out: list[LenientConsentForecast] = []
    for item in items:
        derived = new_lenient_consent_forecast(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_lenient_consent_forecast(item: LenientConsentForecast) -> str:
    return classify_regional_retention_rollup(item.effective_value())
