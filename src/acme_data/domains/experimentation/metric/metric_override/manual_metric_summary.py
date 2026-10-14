"""Manual metric summaries: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.claim.capped_guardrail_mapping import CappedGuardrailMapping
from acme_data.domains.experimentation.guardrail.claim.manual_guardrail_batch import (
    normalize_manual_guardrail_batch_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualMetricSummaryStatus(StrEnum):
    """Where a manual metric summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualMetricSummary:
    """A manual metric summary as the metric team keeps it."""

    code: str
    label: str
    attempts: int
    sample_rate: float
    ceiling: float
    status: ManualMetricSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMetricSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualMetricSummaryStatus) -> bool:
        match self.status:
            case ManualMetricSummaryStatus.PLANNED:
                match next_:
                    case ManualMetricSummaryStatus.SCHEDULED:
                        return True
                return False
            case ManualMetricSummaryStatus.SCHEDULED:
                return next_ == ManualMetricSummaryStatus.IN_PROGRESS
            case ManualMetricSummaryStatus.IN_PROGRESS:
                match next_:
                    case ManualMetricSummaryStatus.COMPLETED | ManualMetricSummaryStatus.CANCELLED:
                        return True
                return False
            case ManualMetricSummaryStatus.COMPLETED:
                return next_ == ManualMetricSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: ManualMetricSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual metric summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual metric summary'} {self.code}"

    def projected_load(self) -> float:
        return round(self.ceiling - float(self.attempts), 2)

    def copy(self) -> ManualMetricSummary:
        return ManualMetricSummary(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            sample_rate=self.sample_rate,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_metric_summary(code: str, label: str) -> ManualMetricSummary:
    """Starts a manual metric summary in status planned."""
    return ManualMetricSummary(
        code=code,
        label=label,
        attempts=0,
        sample_rate=0.0,
        ceiling=0.0,
        status=ManualMetricSummaryStatus.PLANNED,
    )


class ManualMetricSummaryRule(Protocol):
    """A rule a manual metric summary must pass. Check returns its problems, or none."""

    def check(self, item: ManualMetricSummary) -> list[str]: ...


@dataclass
class ManualMetricSummarySampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualMetricSummary) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ManualMetricSummaryLabelLengthRule:
    max_length: int

    def check(self, item: ManualMetricSummary) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMetricSummaryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ManualMetricSummary) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualMetricSummaryValidator:
    """Runs every rule of a manual metric summary."""

    rules: list[ManualMetricSummaryRule]

    def validate(self, item: ManualMetricSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualMetricSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMetricSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_metric_summary_validator() -> ManualMetricSummaryValidator:
    return ManualMetricSummaryValidator(
        rules=[ManualMetricSummarySampleRateRangeRule(min=7.2, max=1594.5), ManualMetricSummaryLabelLengthRule(max_length=86400), ManualMetricSummaryAttemptsRangeRule(min=16, max=32)],
    )


@dataclass
class ManualMetricSummaryView:
    """How screens and exports show a manual metric summary."""

    code_text: str
    label: str
    attempts: str
    sample_rate_text: str
    ceiling: str
    status_label: str


def to_manual_metric_summary_view(item: ManualMetricSummary) -> ManualMetricSummaryView:
    return ManualMetricSummaryView(
        code_text=item.code,
        label=item.label,
        attempts=str(item.attempts),
        sample_rate_text=format(item.sample_rate, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_metric_summary_views(items: list[ManualMetricSummary]) -> list[ManualMetricSummaryView]:
    views: list[ManualMetricSummaryView] = []
    for item in items:
        views.append(to_manual_metric_summary_view(item))
    return views


def sum_manual_metric_summary_view(view: ManualMetricSummaryView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_attempts) + parsed_sample_rate + parsed_ceiling


def merge_manual_metric_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_metric_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_capped_guardrail_mappings_for_summary(items: list[CappedGuardrailMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_manual_metric_summaries_from_mapping(items: list[CappedGuardrailMapping]) -> list[ManualMetricSummary]:
    out: list[ManualMetricSummary] = []
    for item in items:
        derived = new_manual_metric_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_manual_metric_summary(item: ManualMetricSummary) -> str:
    return normalize_manual_guardrail_batch_code(item.code)
