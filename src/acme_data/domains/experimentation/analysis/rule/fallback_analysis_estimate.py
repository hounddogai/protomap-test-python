"""Fallback analysis estimates: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.agreement.adaptive_analysis_threshold import (
    adaptive_analysis_threshold_bucket,
)
from acme_data.domains.experimentation.analysis.agreement.tiered_analysis_agreement import TieredAnalysisAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackAnalysisEstimateStatus(StrEnum):
    """Where a fallback analysis estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackAnalysisEstimate:
    """The record of a fallback analysis estimate and its current status."""

    code: str
    title: str
    budget: float
    expires_at: int
    region: str
    status: FallbackAnalysisEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAnalysisEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackAnalysisEstimateStatus) -> bool:
        match self.status:
            case FallbackAnalysisEstimateStatus.CREATED:
                match next_:
                    case FallbackAnalysisEstimateStatus.VALIDATED | FallbackAnalysisEstimateStatus.RETIRED:
                        return True
                return False
            case FallbackAnalysisEstimateStatus.VALIDATED:
                return next_ == FallbackAnalysisEstimateStatus.PUBLISHED or next_ == FallbackAnalysisEstimateStatus.RETIRED
            case FallbackAnalysisEstimateStatus.PUBLISHED:
                match next_:
                    case FallbackAnalysisEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackAnalysisEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback analysis estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(float(self.expires_at) + self.budget, 2)

    def copy(self) -> FallbackAnalysisEstimate:
        return FallbackAnalysisEstimate(
            code=self.code,
            title=self.title,
            budget=self.budget,
            expires_at=self.expires_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_analysis_estimate(code: str, title: str) -> FallbackAnalysisEstimate:
    """Starts a fallback analysis estimate in status created."""
    return FallbackAnalysisEstimate(
        code=code,
        title=title,
        budget=0.0,
        expires_at=0,
        region="",
        status=FallbackAnalysisEstimateStatus.CREATED,
    )


class FallbackAnalysisEstimateRule(Protocol):
    """A rule a fallback analysis estimate must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAnalysisEstimate) -> list[str]: ...


@dataclass
class FallbackAnalysisEstimateAllowedRegionRule:
    allowed: list[str]

    def check(self, item: FallbackAnalysisEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is above maximum"]
        return []


@dataclass
class FallbackAnalysisEstimateRequiredCodeRule:
    message: str

    def check(self, item: FallbackAnalysisEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAnalysisEstimateExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackAnalysisEstimate) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAnalysisEstimateRequiredRegionRule:
    message: str

    def check(self, item: FallbackAnalysisEstimate) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAnalysisEstimateValidator:
    """Runs every rule of a fallback analysis estimate."""

    rules: list[FallbackAnalysisEstimateRule]

    def validate(self, item: FallbackAnalysisEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAnalysisEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAnalysisEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_analysis_estimate_validator() -> FallbackAnalysisEstimateValidator:
    return FallbackAnalysisEstimateValidator(
        rules=[FallbackAnalysisEstimateAllowedRegionRule(allowed=["tiered", "legacy", "rolling"]), FallbackAnalysisEstimateRequiredCodeRule(message="fallback analysis estimate needs an entry"), FallbackAnalysisEstimateExpiresAtRangeRule(min=16, max=86400), FallbackAnalysisEstimateRequiredRegionRule(message="fallback analysis estimate needs a value")],
    )


@dataclass
class FallbackAnalysisEstimateView:
    """How screens and exports show a fallback analysis estimate."""

    code: str
    title_text: str
    budget: str
    expires_at_text: str
    region: str
    status_label: str


def to_fallback_analysis_estimate_view(item: FallbackAnalysisEstimate) -> FallbackAnalysisEstimateView:
    return FallbackAnalysisEstimateView(
        code=item.code,
        title_text=item.title,
        budget=format(item.budget, ".2f"),
        expires_at_text=str(item.expires_at),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_analysis_estimate_views(
    items: list[FallbackAnalysisEstimate],
) -> list[FallbackAnalysisEstimateView]:
    views: list[FallbackAnalysisEstimateView] = []
    for item in items:
        views.append(to_fallback_analysis_estimate_view(item))
    return views


def sum_fallback_analysis_estimate_view(view: FallbackAnalysisEstimateView) -> float:
    parsed_budget = float(view.budget)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_budget + float(parsed_expires_at)


@dataclass
class FallbackAnalysisEstimateReport:
    """Totals of fallback analysis estimates by region."""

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


def build_fallback_analysis_estimate_report(
    title: str,
    items: list[FallbackAnalysisEstimate],
    clock: Clock,
) -> FallbackAnalysisEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackAnalysisEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_fallback_analysis_estimate_code(code: str) -> str:
    """Puts a fallback analysis estimate code in its canonical FAE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FAE-"):
        return clean
    return f"FAE-{clean.replace(' ', '-')}"


def merge_fallback_analysis_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_fallback_analysis_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-analysis-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_analysis_agreements_for_estimate(items: list[TieredAnalysisAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_fallback_analysis_estimates_from_agreement(
    items: list[TieredAnalysisAgreement],
) -> list[FallbackAnalysisEstimate]:
    out: list[FallbackAnalysisEstimate] = []
    for item in items:
        derived = new_fallback_analysis_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_fallback_analysis_estimate(item: FallbackAnalysisEstimate) -> str:
    return adaptive_analysis_threshold_bucket(item.effective_total())
