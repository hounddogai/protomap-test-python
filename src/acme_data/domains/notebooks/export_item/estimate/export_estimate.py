"""Export estimates: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExportEstimateStatus(StrEnum):
    """Where a export estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExportEstimate:
    """The record of a export estimate and its current status."""

    code: str
    label: str
    watermark: int
    archived: bool
    freshness_hours: int
    status: ExportEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExportEstimateStatus) -> bool:
        match self.status:
            case ExportEstimateStatus.CREATED:
                match next_:
                    case ExportEstimateStatus.VALIDATED:
                        return True
                return False
            case ExportEstimateStatus.VALIDATED:
                match next_:
                    case ExportEstimateStatus.PUBLISHED | ExportEstimateStatus.RETIRED:
                        return True
                return False
            case ExportEstimateStatus.PUBLISHED:
                return next_ == ExportEstimateStatus.RETIRED
        return False

    def move_to(self, next_: ExportEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'export estimate'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.freshness_hours) + float(self.watermark), 2)

    def copy(self) -> ExportEstimate:
        return ExportEstimate(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            archived=self.archived,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_export_estimate(code: str, label: str) -> ExportEstimate:
    """Starts a export estimate in status created."""
    return ExportEstimate(
        code=code,
        label=label,
        watermark=0,
        archived=False,
        freshness_hours=0,
        status=ExportEstimateStatus.CREATED,
    )


class ExportEstimateRule(Protocol):
    """A rule a export estimate must pass. Check returns its problems, or none."""

    def check(self, item: ExportEstimate) -> list[str]: ...


@dataclass
class ExportEstimateLabelLengthRule:
    max_length: int

    def check(self, item: ExportEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExportEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class ExportEstimateCodeLengthRule:
    max_length: int

    def check(self, item: ExportEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportEstimateRequiredLabelRule:
    message: str

    def check(self, item: ExportEstimate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportEstimateArchivedGuardRule:
    limit: int

    def check(self, item: ExportEstimate) -> list[str]:
        if item.archived and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while archived"]
        return []


@dataclass
class ExportEstimateValidator:
    """Runs every rule of a export estimate."""

    rules: list[ExportEstimateRule]

    def validate(self, item: ExportEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_estimate_validator() -> ExportEstimateValidator:
    return ExportEstimateValidator(
        rules=[ExportEstimateLabelLengthRule(max_length=16), ExportEstimateAllowedCodeRule(allowed=["strict"]), ExportEstimateCodeLengthRule(max_length=16), ExportEstimateRequiredLabelRule(message="export estimate needs a value"), ExportEstimateArchivedGuardRule(limit=16)],
    )


@dataclass
class ExportEstimateView:
    """How screens and exports show a export estimate."""

    code: str
    label: str
    watermark: str
    archived: str
    freshness_hours: str
    status_label: str


def to_export_estimate_view(item: ExportEstimate) -> ExportEstimateView:
    return ExportEstimateView(
        code=item.code,
        label=item.label,
        watermark=str(item.watermark),
        archived=f"{item.archived}",
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_export_estimate_views(items: list[ExportEstimate]) -> list[ExportEstimateView]:
    views: list[ExportEstimateView] = []
    for item in items:
        views.append(to_export_estimate_view(item))
    return views


def sum_export_estimate_view(view: ExportEstimateView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_watermark) + float(parsed_freshness_hours)


@dataclass
class ExportEstimateReport:
    """Totals of export estimates by label."""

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


def build_export_estimate_report(title: str, items: list[ExportEstimate], clock: Clock) -> ExportEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ExportEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def export_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48272.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48272.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_export_estimate(score: float) -> str:
    """Names the band a export estimate score falls in."""
    if score < 18.3:
        return "critical"
    if score < 54.9:
        return "ok"
    if score < 70.0:
        return "watch"
    if score < 75.5:
        return "elevated"
    return "medium"
