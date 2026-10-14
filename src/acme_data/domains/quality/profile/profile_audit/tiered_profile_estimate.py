"""Tiered profile estimates: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredProfileEstimateStatus(StrEnum):
    """Where a tiered profile estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredProfileEstimate:
    """A tiered profile estimate as the profile team keeps it."""

    code: str
    title: str
    null_ratio: float
    sequence: int
    updated_at: int
    watermark: int
    retries: int
    currency: str
    approved: bool
    dataset_id: str
    status: TieredProfileEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredProfileEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredProfileEstimateStatus) -> bool:
        match self.status:
            case TieredProfileEstimateStatus.CREATED:
                match next_:
                    case TieredProfileEstimateStatus.PUBLISHED:
                        return True
                return False
            case TieredProfileEstimateStatus.VALIDATED:
                match next_:
                    case TieredProfileEstimateStatus.PUBLISHED:
                        return True
                return False
            case TieredProfileEstimateStatus.PUBLISHED:
                match next_:
                    case TieredProfileEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredProfileEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered profile estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_total(self) -> float:
        return round(self.null_ratio + float(self.watermark), 2)

    def copy(self) -> TieredProfileEstimate:
        return TieredProfileEstimate(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            sequence=self.sequence,
            updated_at=self.updated_at,
            watermark=self.watermark,
            retries=self.retries,
            currency=self.currency,
            approved=self.approved,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_profile_estimate(code: str, title: str) -> TieredProfileEstimate:
    """Starts a tiered profile estimate in status created."""
    return TieredProfileEstimate(
        code=code,
        title=title,
        null_ratio=0.0,
        sequence=0,
        updated_at=0,
        watermark=0,
        retries=0,
        currency="",
        approved=False,
        dataset_id="",
        status=TieredProfileEstimateStatus.CREATED,
    )


class TieredProfileEstimateRule(Protocol):
    """A rule a tiered profile estimate must pass. Check returns its problems, or none."""

    def check(self, item: TieredProfileEstimate) -> list[str]: ...


@dataclass
class TieredProfileEstimateCodeLengthRule:
    max_length: int

    def check(self, item: TieredProfileEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileEstimateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredProfileEstimate) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredProfileEstimateTitleLengthRule:
    max_length: int

    def check(self, item: TieredProfileEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileEstimateWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: TieredProfileEstimate) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredProfileEstimateRequiredCodeRule:
    message: str

    def check(self, item: TieredProfileEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredProfileEstimateValidator:
    """Runs every rule of a tiered profile estimate."""

    rules: list[TieredProfileEstimateRule]

    def validate(self, item: TieredProfileEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredProfileEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredProfileEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_profile_estimate_validator() -> TieredProfileEstimateValidator:
    return TieredProfileEstimateValidator(
        rules=[TieredProfileEstimateCodeLengthRule(max_length=3600), TieredProfileEstimateUpdatedAtRangeRule(min=120, max=3600), TieredProfileEstimateTitleLengthRule(max_length=80), TieredProfileEstimateWatermarkRangeRule(min=120, max=86400), TieredProfileEstimateRequiredCodeRule(message="tiered profile estimate needs a value")],
    )


@dataclass
class TieredProfileEstimateView:
    """How screens and exports show a tiered profile estimate."""

    code: str
    title: str
    null_ratio: str
    sequence: str
    updated_at: str
    watermark: str
    retries: str
    currency: str
    approved: str
    dataset_id_text: str
    status_label: str


def to_tiered_profile_estimate_view(item: TieredProfileEstimate) -> TieredProfileEstimateView:
    return TieredProfileEstimateView(
        code=item.code,
        title=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        sequence=str(item.sequence),
        updated_at=str(item.updated_at),
        watermark=str(item.watermark),
        retries=str(item.retries),
        currency=truncate(item.currency, 120),
        approved=f"{item.approved}",
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_profile_estimate_views(items: list[TieredProfileEstimate]) -> list[TieredProfileEstimateView]:
    views: list[TieredProfileEstimateView] = []
    for item in items:
        views.append(to_tiered_profile_estimate_view(item))
    return views


def sum_tiered_profile_estimate_view(view: TieredProfileEstimateView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_sequence = int(view.sequence)
    parsed_updated_at = int(view.updated_at)
    return parsed_null_ratio + float(parsed_sequence) + float(parsed_updated_at)


@dataclass
class TieredProfileEstimateReport:
    """Totals of tiered profile estimates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tiered_profile_estimate_report(
    title: str,
    items: list[TieredProfileEstimate],
    clock: Clock,
) -> TieredProfileEstimateReport:
    groups: dict[str, list[TieredProfileEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredProfileEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return TieredProfileEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_profile_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_profile_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72453.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72453.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_profile_estimate(score: float) -> str:
    """Names the band a tiered profile estimate score falls in."""
    if score < 17.4:
        return "watch"
    if score < 18.5:
        return "minimal"
    if score < 88.9:
        return "high"
    return "low"
