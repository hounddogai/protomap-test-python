"""Certification metrics: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.template.seasonal_classification_quota import (
    SeasonalClassificationQuota,
    seasonal_classification_quota_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CertificationMetricStatus(StrEnum):
    """Where a certification metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationMetric:
    """A certification metric. Its code is unique within a tenant."""

    code: str
    label: str
    timezone: str
    margin: float
    attempts: int
    tags: list[str]
    grace_days: int
    limit: int
    contact_email: str
    minimum: float
    status: CertificationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationMetricStatus) -> bool:
        match self.status:
            case CertificationMetricStatus.OPEN:
                return next_ == CertificationMetricStatus.ARCHIVED
            case CertificationMetricStatus.IN_REVIEW:
                match next_:
                    case CertificationMetricStatus.RESOLVED:
                        return True
                return False
            case CertificationMetricStatus.RESOLVED:
                return next_ == CertificationMetricStatus.ARCHIVED
            case CertificationMetricStatus.REOPENED:
                match next_:
                    case CertificationMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.attempts) * self.minimum, 2)

    def copy(self) -> CertificationMetric:
        return CertificationMetric(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            margin=self.margin,
            attempts=self.attempts,
            tags=self.tags,
            grace_days=self.grace_days,
            limit=self.limit,
            contact_email=self.contact_email,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_certification_metric(code: str, label: str) -> CertificationMetric:
    """Starts a certification metric in status open."""
    return CertificationMetric(
        code=code,
        label=label,
        timezone="",
        margin=0.0,
        attempts=0,
        tags=[],
        grace_days=0,
        limit=0,
        contact_email="",
        minimum=0.0,
        status=CertificationMetricStatus.OPEN,
    )


class CertificationMetricRule(Protocol):
    """A rule a certification metric must pass. Check returns its problems, or none."""

    def check(self, item: CertificationMetric) -> list[str]: ...


@dataclass
class CertificationMetricContactEmailLengthRule:
    max_length: int

    def check(self, item: CertificationMetric) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationMetricLimitRangeRule:
    min: int
    max: int

    def check(self, item: CertificationMetric) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class CertificationMetricAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CertificationMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class CertificationMetricValidator:
    """Runs every rule of a certification metric."""

    rules: list[CertificationMetricRule]

    def validate(self, item: CertificationMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_metric_validator() -> CertificationMetricValidator:
    return CertificationMetricValidator(
        rules=[CertificationMetricContactEmailLengthRule(max_length=16), CertificationMetricLimitRangeRule(min=80, max=86400), CertificationMetricAllowedLabelRule(allowed=["adaptive", "global"])],
    )


class CertificationMetricFactor(Protocol):
    """One step of the certification metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationMetric, value: float) -> float: ...


@dataclass
class CapCertificationMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCertificationMetricAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CertificationMetric, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationMetricGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: CertificationMetric, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class FlaggedCertificationMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelCertificationMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CertificationMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCertificationMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationMetricEngine:
    """Runs the certification metric steps in order and keeps a trace of each."""

    steps: list[CertificationMetricFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationMetric) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[CertificationMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_metric_engine(flags: Registry) -> CertificationMetricEngine:
    return CertificationMetricEngine(
        steps=[CapCertificationMetricAdjuster(cap=23710.0), PercentCertificationMetricAdjuster(percent=-13.1), CertificationMetricGraceDaysOffsetAdjuster(weight=1.27), FlaggedCertificationMetricAdjuster(flags=flags, flag="certification-metric-strict", percent=-4.0), LabelCertificationMetricAdjuster(factors={"central": 0.79}), RoundingCertificationMetricAdjuster(step=1.0)],
        trace=[],
        floor=1.7,
        ceiling=81971.9,
    )


@dataclass
class CertificationMetricReport:
    """Totals of certification metrics by label."""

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


def build_certification_metric_report(
    title: str,
    items: list[CertificationMetric],
    clock: Clock,
) -> CertificationMetricReport:
    groups: dict[str, list[CertificationMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return CertificationMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def certification_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def certification_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def certification_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_certification_metric(score: float) -> str:
    """Names the band a certification metric score falls in."""
    if score < 70.2:
        return "minimal"
    if score < 83.9:
        return "ok"
    if score < 88.0:
        return "watch"
    return "low"


def summarize_seasonal_classification_quotas_for_metric(
    items: list[SeasonalClassificationQuota],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_certification_metrics_from_quota(items: list[SeasonalClassificationQuota]) -> list[CertificationMetric]:
    out: list[CertificationMetric] = []
    for item in items:
        derived = new_certification_metric(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_certification_metric(item: CertificationMetric) -> str:
    return seasonal_classification_quota_bucket(item.weighted_volume())
