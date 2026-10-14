"""Default feature view summaries: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.preference.regional_feature_view_assignment import (
    RegionalFeatureViewAssignment,
    regional_feature_view_assignment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultFeatureViewSummaryStatus(StrEnum):
    """Where a default feature view summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultFeatureViewSummary:
    """A default feature view summary. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    region: str
    visible: bool
    locale: str
    dataset_id: str
    row_count: int
    status: DefaultFeatureViewSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultFeatureViewSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultFeatureViewSummaryStatus) -> bool:
        match self.status:
            case DefaultFeatureViewSummaryStatus.CREATED:
                match next_:
                    case DefaultFeatureViewSummaryStatus.VALIDATED | DefaultFeatureViewSummaryStatus.RETIRED:
                        return True
                return False
            case DefaultFeatureViewSummaryStatus.VALIDATED:
                match next_:
                    case DefaultFeatureViewSummaryStatus.PUBLISHED:
                        return True
                return False
            case DefaultFeatureViewSummaryStatus.PUBLISHED:
                match next_:
                    case DefaultFeatureViewSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultFeatureViewSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default feature view summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(float(self.batch_size) - float(self.row_count), 2)

    def copy(self) -> DefaultFeatureViewSummary:
        return DefaultFeatureViewSummary(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            region=self.region,
            visible=self.visible,
            locale=self.locale,
            dataset_id=self.dataset_id,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_feature_view_summary(code: str, label: str) -> DefaultFeatureViewSummary:
    """Starts a default feature view summary in status created."""
    return DefaultFeatureViewSummary(
        code=code,
        label=label,
        batch_size=0,
        region="",
        visible=False,
        locale="",
        dataset_id="",
        row_count=0,
        status=DefaultFeatureViewSummaryStatus.CREATED,
    )


class DefaultFeatureViewSummaryRule(Protocol):
    """A rule a default feature view summary must pass. Check returns its problems, or none."""

    def check(self, item: DefaultFeatureViewSummary) -> list[str]: ...


@dataclass
class DefaultFeatureViewSummaryLabelLengthRule:
    max_length: int

    def check(self, item: DefaultFeatureViewSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultFeatureViewSummaryCodeLengthRule:
    max_length: int

    def check(self, item: DefaultFeatureViewSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultFeatureViewSummaryVisibleGuardRule:
    limit: int

    def check(self, item: DefaultFeatureViewSummary) -> list[str]:
        if item.visible and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while visible"]
        return []


@dataclass
class DefaultFeatureViewSummaryValidator:
    """Runs every rule of a default feature view summary."""

    rules: list[DefaultFeatureViewSummaryRule]

    def validate(self, item: DefaultFeatureViewSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultFeatureViewSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultFeatureViewSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_feature_view_summary_validator() -> DefaultFeatureViewSummaryValidator:
    return DefaultFeatureViewSummaryValidator(
        rules=[DefaultFeatureViewSummaryLabelLengthRule(max_length=120), DefaultFeatureViewSummaryCodeLengthRule(max_length=255), DefaultFeatureViewSummaryVisibleGuardRule(limit=3600)],
    )


class DefaultFeatureViewSummaryModifier(Protocol):
    """One step of the default feature view summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultFeatureViewSummary, value: float) -> float: ...


@dataclass
class TieredDefaultFeatureViewSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultFeatureViewSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultFeatureViewSummaryBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: DefaultFeatureViewSummary, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumDefaultFeatureViewSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultFeatureViewSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDefaultFeatureViewSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultFeatureViewSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultFeatureViewSummaryEngine:
    """Runs the default feature view summary steps in order and keeps a trace of each."""

    steps: list[DefaultFeatureViewSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultFeatureViewSummary) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[DefaultFeatureViewSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_feature_view_summary_engine(flags: Registry) -> DefaultFeatureViewSummaryEngine:
    return DefaultFeatureViewSummaryEngine(
        steps=[TieredDefaultFeatureViewSummaryAdjuster(bounds=[7763.0, 8717.0], rates=[1.19, 0.82]), DefaultFeatureViewSummaryBatchSizeOffsetAdjuster(weight=1.66), MinimumDefaultFeatureViewSummaryAdjuster(minimum=38.0), FlaggedDefaultFeatureViewSummaryAdjuster(flags=flags, flag="default-feature-view-summary-pending", percent=-4.5)],
        trace=[],
        floor=0.1,
        ceiling=60907.0,
    )


@dataclass
class DefaultFeatureViewSummaryView:
    """How screens and exports show a default feature view summary."""

    code: str
    label_text: str
    batch_size_text: str
    region: str
    visible: str
    locale: str
    dataset_id: str
    row_count_text: str
    status_label: str


def to_default_feature_view_summary_view(item: DefaultFeatureViewSummary) -> DefaultFeatureViewSummaryView:
    return DefaultFeatureViewSummaryView(
        code=truncate(item.code, 64),
        label_text=item.label,
        batch_size_text=str(item.batch_size),
        region=item.region,
        visible=f"{item.visible}",
        locale=truncate(item.locale, 80),
        dataset_id=item.dataset_id,
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_default_feature_view_summary_views(
    items: list[DefaultFeatureViewSummary],
) -> list[DefaultFeatureViewSummaryView]:
    views: list[DefaultFeatureViewSummaryView] = []
    for item in items:
        views.append(to_default_feature_view_summary_view(item))
    return views


def sum_default_feature_view_summary_view(view: DefaultFeatureViewSummaryView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_batch_size) + float(parsed_row_count)


@dataclass
class DefaultFeatureViewSummaryReport:
    """Totals of default feature view summaries by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_default_feature_view_summary_report(
    title: str,
    items: list[DefaultFeatureViewSummary],
    clock: Clock,
) -> DefaultFeatureViewSummaryReport:
    groups: dict[str, list[DefaultFeatureViewSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultFeatureViewSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return DefaultFeatureViewSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_default_feature_view_summary(score: float) -> str:
    """Names the band a default feature view summary score falls in."""
    if score < 5.1:
        return "high"
    if score < 12.5:
        return "ok"
    if score < 67.6:
        return "watch"
    if score < 94.8:
        return "elevated"
    return "medium"


def merge_default_feature_view_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_feature_view_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_regional_feature_view_assignments_for_summary(
    items: list[RegionalFeatureViewAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_feature_view_summaries_from_assignment(
    items: list[RegionalFeatureViewAssignment],
) -> list[DefaultFeatureViewSummary]:
    out: list[DefaultFeatureViewSummary] = []
    for item in items:
        derived = new_default_feature_view_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_default_feature_view_summary(item: DefaultFeatureViewSummary) -> float:
    return regional_feature_view_assignment_weight(2, True)
