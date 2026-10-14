"""Seasonal exposure claims: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.assignment.lenient_variant_override import (
    normalize_lenient_variant_override_code,
)
from acme_data.domains.experimentation.variant.assignment.regional_variant_assignment import (
    RegionalVariantAssignment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalExposureClaimStatus(StrEnum):
    """Where a seasonal exposure claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalExposureClaim:
    """A seasonal exposure claim. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    score: float
    reviewer: str
    approved: bool
    freshness_hours: int
    null_ratio: float
    status: SeasonalExposureClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExposureClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExposureClaimStatus) -> bool:
        match self.status:
            case SeasonalExposureClaimStatus.CREATED:
                return next_ == SeasonalExposureClaimStatus.VALIDATED
            case SeasonalExposureClaimStatus.VALIDATED:
                match next_:
                    case SeasonalExposureClaimStatus.PUBLISHED | SeasonalExposureClaimStatus.RETIRED:
                        return True
                return False
            case SeasonalExposureClaimStatus.PUBLISHED:
                match next_:
                    case SeasonalExposureClaimStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExposureClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal exposure claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.freshness_hours) - self.score, 2)

    def copy(self) -> SeasonalExposureClaim:
        return SeasonalExposureClaim(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            score=self.score,
            reviewer=self.reviewer,
            approved=self.approved,
            freshness_hours=self.freshness_hours,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_exposure_claim(code: str, name: str) -> SeasonalExposureClaim:
    """Starts a seasonal exposure claim in status created."""
    return SeasonalExposureClaim(
        code=code,
        name=name,
        created_at=0,
        score=0.0,
        reviewer="",
        approved=False,
        freshness_hours=0,
        null_ratio=0.0,
        status=SeasonalExposureClaimStatus.CREATED,
    )


class SeasonalExposureClaimRule(Protocol):
    """A rule a seasonal exposure claim must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExposureClaim) -> list[str]: ...


@dataclass
class SeasonalExposureClaimCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExposureClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExposureClaimRequiredNameRule:
    message: str

    def check(self, item: SeasonalExposureClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExposureClaimRequiredReviewerRule:
    message: str

    def check(self, item: SeasonalExposureClaim) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExposureClaimReviewerLengthRule:
    max_length: int

    def check(self, item: SeasonalExposureClaim) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExposureClaimCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExposureClaim) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExposureClaimValidator:
    """Runs every rule of a seasonal exposure claim."""

    rules: list[SeasonalExposureClaimRule]

    def validate(self, item: SeasonalExposureClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExposureClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExposureClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_exposure_claim_validator() -> SeasonalExposureClaimValidator:
    return SeasonalExposureClaimValidator(
        rules=[SeasonalExposureClaimCodeLengthRule(max_length=3600), SeasonalExposureClaimRequiredNameRule(message="seasonal exposure claim needs an entry"), SeasonalExposureClaimRequiredReviewerRule(message="seasonal exposure claim needs a value"), SeasonalExposureClaimReviewerLengthRule(max_length=1000), SeasonalExposureClaimCreatedAtRangeRule(min=120, max=1000)],
    )


@dataclass
class SeasonalExposureClaimView:
    """How screens and exports show a seasonal exposure claim."""

    code: str
    name: str
    created_at_text: str
    score: str
    reviewer: str
    approved_text: str
    freshness_hours_text: str
    null_ratio_text: str
    status_label: str


def to_seasonal_exposure_claim_view(item: SeasonalExposureClaim) -> SeasonalExposureClaimView:
    return SeasonalExposureClaimView(
        code=item.code,
        name=truncate(item.name, 120),
        created_at_text=str(item.created_at),
        score=format(item.score, ".2f"),
        reviewer=item.reviewer,
        approved_text=f"{item.approved}",
        freshness_hours_text=str(item.freshness_hours),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_exposure_claim_views(items: list[SeasonalExposureClaim]) -> list[SeasonalExposureClaimView]:
    views: list[SeasonalExposureClaimView] = []
    for item in items:
        views.append(to_seasonal_exposure_claim_view(item))
    return views


def sum_seasonal_exposure_claim_view(view: SeasonalExposureClaimView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_score = float(view.score)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_created_at) + parsed_score + float(parsed_freshness_hours)


@dataclass
class SeasonalExposureClaimReport:
    """Totals of seasonal exposure claims by name."""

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


def build_seasonal_exposure_claim_report(
    title: str,
    items: list[SeasonalExposureClaim],
    clock: Clock,
) -> SeasonalExposureClaimReport:
    groups: dict[str, list[SeasonalExposureClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalExposureClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return SeasonalExposureClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_exposure_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_seasonal_exposure_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_exposure_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85258.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85258.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_variant_assignments_for_claim(items: list[RegionalVariantAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_seasonal_exposure_claims_from_assignment(
    items: list[RegionalVariantAssignment],
) -> list[SeasonalExposureClaim]:
    out: list[SeasonalExposureClaim] = []
    for item in items:
        derived = new_seasonal_exposure_claim(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_seasonal_exposure_claim(item: SeasonalExposureClaim) -> str:
    return normalize_lenient_variant_override_code(item.code)
