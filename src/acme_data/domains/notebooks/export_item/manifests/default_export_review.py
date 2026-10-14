"""Default export reviews: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultExportReviewStatus(StrEnum):
    """Where a default export review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultExportReview:
    """The record of a default export review and its current status."""

    code: str
    name: str
    column: str
    country: str
    summary: str
    row_count: int
    window_days: int
    tags: list[str]
    external_ref: str
    freshness_hours: int
    region: str
    status: DefaultExportReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExportReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultExportReviewStatus) -> bool:
        match self.status:
            case DefaultExportReviewStatus.PLANNED:
                return next_ == DefaultExportReviewStatus.CANCELLED
            case DefaultExportReviewStatus.SCHEDULED:
                return next_ == DefaultExportReviewStatus.IN_PROGRESS or next_ == DefaultExportReviewStatus.COMPLETED
            case DefaultExportReviewStatus.IN_PROGRESS:
                match next_:
                    case DefaultExportReviewStatus.COMPLETED | DefaultExportReviewStatus.CANCELLED:
                        return True
                return False
            case DefaultExportReviewStatus.COMPLETED:
                match next_:
                    case DefaultExportReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultExportReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default export review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.freshness_hours) * float(self.row_count), 2)

    def copy(self) -> DefaultExportReview:
        return DefaultExportReview(
            code=self.code,
            name=self.name,
            column=self.column,
            country=self.country,
            summary=self.summary,
            row_count=self.row_count,
            window_days=self.window_days,
            tags=self.tags,
            external_ref=self.external_ref,
            freshness_hours=self.freshness_hours,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_export_review(code: str, name: str) -> DefaultExportReview:
    """Starts a default export review in status planned."""
    return DefaultExportReview(
        code=code,
        name=name,
        column="",
        country="",
        summary="",
        row_count=0,
        window_days=0,
        tags=[],
        external_ref="",
        freshness_hours=0,
        region="",
        status=DefaultExportReviewStatus.PLANNED,
    )


class DefaultExportReviewRule(Protocol):
    """A rule a default export review must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExportReview) -> list[str]: ...


@dataclass
class DefaultExportReviewWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultExportReview) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExportReviewColumnLengthRule:
    max_length: int

    def check(self, item: DefaultExportReview) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportReviewCodeLengthRule:
    max_length: int

    def check(self, item: DefaultExportReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExportReviewRequiredColumnRule:
    message: str

    def check(self, item: DefaultExportReview) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExportReviewCodePrefixRule:
    prefix: str

    def check(self, item: DefaultExportReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultExportReviewValidator:
    """Runs every rule of a default export review."""

    rules: list[DefaultExportReviewRule]

    def validate(self, item: DefaultExportReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExportReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExportReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_export_review_validator() -> DefaultExportReviewValidator:
    return DefaultExportReviewValidator(
        rules=[DefaultExportReviewWindowDaysRangeRule(min=80, max=120), DefaultExportReviewColumnLengthRule(max_length=120), DefaultExportReviewCodeLengthRule(max_length=80), DefaultExportReviewRequiredColumnRule(message="default export review needs an entry"), DefaultExportReviewCodePrefixRule(prefix="ACM")],
    )


@dataclass
class DefaultExportReviewReport:
    """Totals of default export reviews by country."""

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


def build_default_export_review_report(
    title: str,
    items: list[DefaultExportReview],
    clock: Clock,
) -> DefaultExportReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultExportReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_default_export_review(score: float) -> str:
    """Names the band a default export review score falls in."""
    if score < 4.7:
        return "watch"
    if score < 26.1:
        return "minimal"
    if score < 78.2:
        return "low"
    if score < 92.9:
        return "elevated"
    return "ok"


def probe_default_export_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-export-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def default_export_review_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
