"""Scheduled budget scores: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledBudgetScoreStatus(StrEnum):
    """Where a scheduled budget score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledBudgetScore:
    """A scheduled budget score. Its code is unique within a tenant."""

    code: str
    name: str
    reviewer: str
    country: str
    segment: str
    ends_at: int
    minimum: float
    schema_version: int
    contact_email: str
    expires_at: int
    floor_value: float
    status: ScheduledBudgetScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledBudgetScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledBudgetScoreStatus) -> bool:
        match self.status:
            case ScheduledBudgetScoreStatus.DRAFT:
                return next_ == ScheduledBudgetScoreStatus.PENDING or next_ == ScheduledBudgetScoreStatus.CLOSED
            case ScheduledBudgetScoreStatus.PENDING:
                match next_:
                    case ScheduledBudgetScoreStatus.CLOSED:
                        return True
                return False
            case ScheduledBudgetScoreStatus.ACTIVE:
                return next_ == ScheduledBudgetScoreStatus.CLOSED
            case ScheduledBudgetScoreStatus.SUSPENDED:
                return next_ == ScheduledBudgetScoreStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledBudgetScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled budget score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(float(self.ends_at) * self.minimum, 2)

    def copy(self) -> ScheduledBudgetScore:
        return ScheduledBudgetScore(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            country=self.country,
            segment=self.segment,
            ends_at=self.ends_at,
            minimum=self.minimum,
            schema_version=self.schema_version,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_budget_score(code: str, name: str) -> ScheduledBudgetScore:
    """Starts a scheduled budget score in status draft."""
    return ScheduledBudgetScore(
        code=code,
        name=name,
        reviewer="",
        country="",
        segment="",
        ends_at=0,
        minimum=0.0,
        schema_version=0,
        contact_email="",
        expires_at=0,
        floor_value=0.0,
        status=ScheduledBudgetScoreStatus.DRAFT,
    )


class ScheduledBudgetScoreRule(Protocol):
    """A rule a scheduled budget score must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledBudgetScore) -> list[str]: ...


@dataclass
class ScheduledBudgetScoreRequiredCodeRule:
    message: str

    def check(self, item: ScheduledBudgetScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBudgetScoreRequiredCountryRule:
    message: str

    def check(self, item: ScheduledBudgetScore) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBudgetScoreCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledBudgetScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledBudgetScoreRequiredNameRule:
    message: str

    def check(self, item: ScheduledBudgetScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBudgetScoreReviewerLengthRule:
    max_length: int

    def check(self, item: ScheduledBudgetScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledBudgetScoreValidator:
    """Runs every rule of a scheduled budget score."""

    rules: list[ScheduledBudgetScoreRule]

    def validate(self, item: ScheduledBudgetScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledBudgetScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledBudgetScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_budget_score_validator() -> ScheduledBudgetScoreValidator:
    return ScheduledBudgetScoreValidator(
        rules=[ScheduledBudgetScoreRequiredCodeRule(message="scheduled budget score needs an entry"), ScheduledBudgetScoreRequiredCountryRule(message="scheduled budget score needs this field"), ScheduledBudgetScoreCodePrefixRule(prefix="REF"), ScheduledBudgetScoreRequiredNameRule(message="scheduled budget score needs an entry"), ScheduledBudgetScoreReviewerLengthRule(max_length=80)],
    )


@dataclass
class ScheduledBudgetScoreView:
    """How screens and exports show a scheduled budget score."""

    code: str
    name: str
    reviewer: str
    country: str
    segment: str
    ends_at: str
    minimum: str
    schema_version: str
    contact_email: str
    expires_at: str
    floor_value_text: str
    status_label: str


def to_scheduled_budget_score_view(item: ScheduledBudgetScore) -> ScheduledBudgetScoreView:
    return ScheduledBudgetScoreView(
        code=item.code,
        name=item.name,
        reviewer=item.reviewer,
        country=item.country,
        segment=item.segment,
        ends_at=str(item.ends_at),
        minimum=format(item.minimum, ".2f"),
        schema_version=str(item.schema_version),
        contact_email=item.contact_email,
        expires_at=str(item.expires_at),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_budget_score_views(items: list[ScheduledBudgetScore]) -> list[ScheduledBudgetScoreView]:
    views: list[ScheduledBudgetScoreView] = []
    for item in items:
        views.append(to_scheduled_budget_score_view(item))
    return views


def sum_scheduled_budget_score_view(view: ScheduledBudgetScoreView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_minimum = float(view.minimum)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_ends_at) + parsed_minimum + float(parsed_schema_version)


@dataclass
class ScheduledBudgetScoreReport:
    """Totals of scheduled budget scores by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_scheduled_budget_score_report(
    title: str,
    items: list[ScheduledBudgetScore],
    clock: Clock,
) -> ScheduledBudgetScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledBudgetScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_budget_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_scheduled_budget_score(score: float) -> str:
    """Names the band a scheduled budget score score falls in."""
    if score < 21.2:
        return "watch"
    if score < 63.5:
        return "medium"
    if score < 67.4:
        return "low"
    if score < 93.6:
        return "critical"
    return "minimal"


def scheduled_budget_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
