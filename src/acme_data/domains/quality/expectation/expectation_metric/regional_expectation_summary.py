"""Regional expectation summaries: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.score.default_quarantine_score import classify_default_quarantine_score
from acme_data.domains.quality.quarantine.score.scheduled_quarantine_rule import ScheduledQuarantineRule
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalExpectationSummaryStatus(StrEnum):
    """Where a regional expectation summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalExpectationSummary:
    """The record of a regional expectation summary and its current status."""

    code: str
    name: str
    grace_days: int
    updated_at: int
    unit: str
    duration_minutes: int
    external_ref: str
    description: str
    title: str
    score: float
    summary: str
    status: RegionalExpectationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExpectationSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalExpectationSummaryStatus) -> bool:
        match self.status:
            case RegionalExpectationSummaryStatus.PLANNED:
                return next_ == RegionalExpectationSummaryStatus.COMPLETED
            case RegionalExpectationSummaryStatus.SCHEDULED:
                return next_ == RegionalExpectationSummaryStatus.IN_PROGRESS or next_ == RegionalExpectationSummaryStatus.CANCELLED
            case RegionalExpectationSummaryStatus.IN_PROGRESS:
                return next_ == RegionalExpectationSummaryStatus.CANCELLED
            case RegionalExpectationSummaryStatus.COMPLETED:
                match next_:
                    case RegionalExpectationSummaryStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalExpectationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional expectation summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(float(self.updated_at) + float(self.duration_minutes), 2)

    def copy(self) -> RegionalExpectationSummary:
        return RegionalExpectationSummary(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            updated_at=self.updated_at,
            unit=self.unit,
            duration_minutes=self.duration_minutes,
            external_ref=self.external_ref,
            description=self.description,
            title=self.title,
            score=self.score,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_expectation_summary(code: str, name: str) -> RegionalExpectationSummary:
    """Starts a regional expectation summary in status planned."""
    return RegionalExpectationSummary(
        code=code,
        name=name,
        grace_days=0,
        updated_at=0,
        unit="",
        duration_minutes=0,
        external_ref="",
        description="",
        title="",
        score=0.0,
        summary="",
        status=RegionalExpectationSummaryStatus.PLANNED,
    )


class RegionalExpectationSummaryRule(Protocol):
    """A rule a regional expectation summary must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExpectationSummary) -> list[str]: ...


@dataclass
class RegionalExpectationSummaryUnitLengthRule:
    max_length: int

    def check(self, item: RegionalExpectationSummary) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExpectationSummaryRequiredExternalRefRule:
    message: str

    def check(self, item: RegionalExpectationSummary) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExpectationSummaryRequiredNameRule:
    message: str

    def check(self, item: RegionalExpectationSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExpectationSummaryCodePrefixRule:
    prefix: str

    def check(self, item: RegionalExpectationSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalExpectationSummaryUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalExpectationSummary) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExpectationSummaryNameLengthRule:
    max_length: int

    def check(self, item: RegionalExpectationSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExpectationSummaryValidator:
    """Runs every rule of a regional expectation summary."""

    rules: list[RegionalExpectationSummaryRule]

    def validate(self, item: RegionalExpectationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalExpectationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExpectationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_expectation_summary_validator() -> RegionalExpectationSummaryValidator:
    return RegionalExpectationSummaryValidator(
        rules=[RegionalExpectationSummaryUnitLengthRule(max_length=255), RegionalExpectationSummaryRequiredExternalRefRule(message="regional expectation summary needs this field"), RegionalExpectationSummaryRequiredNameRule(message="regional expectation summary needs a value"), RegionalExpectationSummaryCodePrefixRule(prefix="X"), RegionalExpectationSummaryUpdatedAtRangeRule(min=1000, max=86400), RegionalExpectationSummaryNameLengthRule(max_length=255)],
    )


@dataclass
class RegionalExpectationSummaryView:
    """How screens and exports show a regional expectation summary."""

    code_text: str
    name: str
    grace_days: str
    updated_at: str
    unit: str
    duration_minutes: str
    external_ref: str
    description: str
    title_text: str
    score_text: str
    summary: str
    status_label: str


def to_regional_expectation_summary_view(item: RegionalExpectationSummary) -> RegionalExpectationSummaryView:
    return RegionalExpectationSummaryView(
        code_text=item.code,
        name=truncate(item.name, 80),
        grace_days=str(item.grace_days),
        updated_at=str(item.updated_at),
        unit=item.unit,
        duration_minutes=str(item.duration_minutes),
        external_ref=item.external_ref,
        description=item.description,
        title_text=truncate(item.title, 120),
        score_text=format(item.score, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_regional_expectation_summary_views(
    items: list[RegionalExpectationSummary],
) -> list[RegionalExpectationSummaryView]:
    views: list[RegionalExpectationSummaryView] = []
    for item in items:
        views.append(to_regional_expectation_summary_view(item))
    return views


def sum_regional_expectation_summary_view(view: RegionalExpectationSummaryView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_updated_at = int(view.updated_at)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_grace_days) + float(parsed_updated_at) + float(parsed_duration_minutes)


def regional_expectation_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 82524.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 82524.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_expectation_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_regional_expectation_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_expectation_summary(score: float) -> str:
    """Names the band a regional expectation summary score falls in."""
    if score < 13.7:
        return "low"
    if score < 46.3:
        return "watch"
    if score < 54.1:
        return "ok"
    if score < 97.4:
        return "minimal"
    return "elevated"


def summarize_scheduled_quarantine_rules_for_summary(items: list[ScheduledQuarantineRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_regional_expectation_summaries_from_rule(
    items: list[ScheduledQuarantineRule],
) -> list[RegionalExpectationSummary]:
    out: list[RegionalExpectationSummary] = []
    for item in items:
        derived = new_regional_expectation_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_regional_expectation_summary(item: RegionalExpectationSummary) -> str:
    return classify_default_quarantine_score(item.adjusted_value())
