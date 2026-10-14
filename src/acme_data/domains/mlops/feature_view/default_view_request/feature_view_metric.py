"""Feature view metrics: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewMetricStatus(StrEnum):
    """Where a feature view metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FeatureViewMetric:
    """A feature view metric. Its code is unique within a tenant."""

    code: str
    name: str
    title: str
    partition: str
    sample_rate: float
    weight: float
    amount: float
    limit: int
    created_at: int
    status: FeatureViewMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewMetricStatus) -> bool:
        match self.status:
            case FeatureViewMetricStatus.OPEN:
                match next_:
                    case FeatureViewMetricStatus.REOPENED:
                        return True
                return False
            case FeatureViewMetricStatus.IN_REVIEW:
                match next_:
                    case FeatureViewMetricStatus.RESOLVED | FeatureViewMetricStatus.ARCHIVED:
                        return True
                return False
            case FeatureViewMetricStatus.RESOLVED:
                return next_ == FeatureViewMetricStatus.ARCHIVED
            case FeatureViewMetricStatus.REOPENED:
                return next_ == FeatureViewMetricStatus.ARCHIVED
        return False

    def move_to(self, next_: FeatureViewMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(self.weight + self.sample_rate, 2)

    def copy(self) -> FeatureViewMetric:
        return FeatureViewMetric(
            code=self.code,
            name=self.name,
            title=self.title,
            partition=self.partition,
            sample_rate=self.sample_rate,
            weight=self.weight,
            amount=self.amount,
            limit=self.limit,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_metric(code: str, name: str) -> FeatureViewMetric:
    """Starts a feature view metric in status open."""
    return FeatureViewMetric(
        code=code,
        name=name,
        title="",
        partition="",
        sample_rate=0.0,
        weight=0.0,
        amount=0.0,
        limit=0,
        created_at=0,
        status=FeatureViewMetricStatus.OPEN,
    )


class FeatureViewMetricRule(Protocol):
    """A rule a feature view metric must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewMetric) -> list[str]: ...


@dataclass
class FeatureViewMetricCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewMetricAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: FeatureViewMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is below minimum"]
        return []


@dataclass
class FeatureViewMetricTitleLengthRule:
    max_length: int

    def check(self, item: FeatureViewMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewMetricNameLengthRule:
    max_length: int

    def check(self, item: FeatureViewMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewMetricValidator:
    """Runs every rule of a feature view metric."""

    rules: list[FeatureViewMetricRule]

    def validate(self, item: FeatureViewMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_metric_validator() -> FeatureViewMetricValidator:
    return FeatureViewMetricValidator(
        rules=[FeatureViewMetricCodePrefixRule(prefix="Q"), FeatureViewMetricAllowedPartitionRule(allowed=[]), FeatureViewMetricTitleLengthRule(max_length=3600), FeatureViewMetricNameLengthRule(max_length=16)],
    )


@dataclass
class FeatureViewMetricView:
    """How screens and exports show a feature view metric."""

    code: str
    name_text: str
    title: str
    partition: str
    sample_rate_text: str
    weight_text: str
    amount: str
    limit_text: str
    created_at: str
    status_label: str


def to_feature_view_metric_view(item: FeatureViewMetric) -> FeatureViewMetricView:
    return FeatureViewMetricView(
        code=item.code,
        name_text=truncate(item.name, 120),
        title=item.title,
        partition=item.partition,
        sample_rate_text=format(item.sample_rate, ".2f"),
        weight_text=format(item.weight, ".2f"),
        amount=format(item.amount, ".2f"),
        limit_text=str(item.limit),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_metric_views(items: list[FeatureViewMetric]) -> list[FeatureViewMetricView]:
    views: list[FeatureViewMetricView] = []
    for item in items:
        views.append(to_feature_view_metric_view(item))
    return views


def sum_feature_view_metric_view(view: FeatureViewMetricView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_weight = float(view.weight_text)
    parsed_amount = float(view.amount)
    return parsed_sample_rate + parsed_weight + parsed_amount


@dataclass
class FeatureViewMetricReport:
    """Totals of feature view metrics by name."""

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


def build_feature_view_metric_report(
    title: str,
    items: list[FeatureViewMetric],
    clock: Clock,
) -> FeatureViewMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def feature_view_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63423.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63423.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_feature_view_metric(score: float) -> str:
    """Names the band a feature view metric score falls in."""
    if score < 29.5:
        return "medium"
    if score < 59.6:
        return "watch"
    if score < 62.0:
        return "low"
    return "elevated"
