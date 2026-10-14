"""Legacy idle cluster summaries: the record, its policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.costops.budget.allocation.budget_tier import BudgetTier
from acme_data.domains.costops.budget.allocation.tiered_budget_allocation import (
    normalize_tiered_budget_allocation_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacyIdleClusterSummaryStatus(StrEnum):
    """Where a legacy idle cluster summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyIdleClusterSummary:
    """The record of a legacy idle cluster summary and its current status."""

    code: str
    name: str
    segment: str
    notes: str
    title: str
    score: float
    status: LegacyIdleClusterSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIdleClusterSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyIdleClusterSummaryStatus) -> bool:
        match self.status:
            case LegacyIdleClusterSummaryStatus.OPEN:
                return next_ == LegacyIdleClusterSummaryStatus.RESOLVED or next_ == LegacyIdleClusterSummaryStatus.ARCHIVED
            case LegacyIdleClusterSummaryStatus.IN_REVIEW:
                match next_:
                    case LegacyIdleClusterSummaryStatus.ARCHIVED:
                        return True
                return False
            case LegacyIdleClusterSummaryStatus.RESOLVED:
                match next_:
                    case LegacyIdleClusterSummaryStatus.REOPENED | LegacyIdleClusterSummaryStatus.ARCHIVED:
                        return True
                return False
            case LegacyIdleClusterSummaryStatus.REOPENED:
                return next_ == LegacyIdleClusterSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyIdleClusterSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy idle cluster summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LegacyIdleClusterSummary:
        return LegacyIdleClusterSummary(
            code=self.code,
            name=self.name,
            segment=self.segment,
            notes=self.notes,
            title=self.title,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_idle_cluster_summary(code: str, name: str) -> LegacyIdleClusterSummary:
    """Starts a legacy idle cluster summary in status open."""
    return LegacyIdleClusterSummary(
        code=code,
        name=name,
        segment="",
        notes="",
        title="",
        score=0.0,
        status=LegacyIdleClusterSummaryStatus.OPEN,
    )


def merge_legacy_idle_cluster_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_legacy_idle_cluster_summary(score: float) -> str:
    """Names the band a legacy idle cluster summary score falls in."""
    if score < 73.8:
        return "critical"
    if score < 77.8:
        return "low"
    if score < 92.4:
        return "elevated"
    if score < 93.4:
        return "minimal"
    return "medium"


def legacy_idle_cluster_summary_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def legacy_idle_cluster_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61638.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61638.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_budget_tiers_for_summary(items: list[BudgetTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_legacy_idle_cluster_summaries_from_tier(items: list[BudgetTier]) -> list[LegacyIdleClusterSummary]:
    out: list[LegacyIdleClusterSummary] = []
    for item in items:
        derived = new_legacy_idle_cluster_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_legacy_idle_cluster_summary(item: LegacyIdleClusterSummary) -> str:
    return normalize_tiered_budget_allocation_code(item.code)
