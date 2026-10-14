"""Seasonal analysis baselines: the record, its reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalAnalysisBaselineStatus(StrEnum):
    """Where a seasonal analysis baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalAnalysisBaseline:
    """A seasonal analysis baseline. Its code is unique within a tenant."""

    code: str
    name: str
    column: str
    retries: int
    partition: str
    discount: float
    source: str
    description: str
    batch_size: int
    pinned: bool
    status: SeasonalAnalysisBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAnalysisBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAnalysisBaselineStatus) -> bool:
        match self.status:
            case SeasonalAnalysisBaselineStatus.OPEN:
                return next_ == SeasonalAnalysisBaselineStatus.IN_REVIEW
            case SeasonalAnalysisBaselineStatus.IN_REVIEW:
                match next_:
                    case SeasonalAnalysisBaselineStatus.REOPENED | SeasonalAnalysisBaselineStatus.ARCHIVED:
                        return True
                return False
            case SeasonalAnalysisBaselineStatus.RESOLVED:
                match next_:
                    case SeasonalAnalysisBaselineStatus.REOPENED:
                        return True
                return False
            case SeasonalAnalysisBaselineStatus.REOPENED:
                return next_ == SeasonalAnalysisBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalAnalysisBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal analysis baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(self.discount - float(self.batch_size), 2)

    def copy(self) -> SeasonalAnalysisBaseline:
        return SeasonalAnalysisBaseline(
            code=self.code,
            name=self.name,
            column=self.column,
            retries=self.retries,
            partition=self.partition,
            discount=self.discount,
            source=self.source,
            description=self.description,
            batch_size=self.batch_size,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_analysis_baseline(code: str, name: str) -> SeasonalAnalysisBaseline:
    """Starts a seasonal analysis baseline in status open."""
    return SeasonalAnalysisBaseline(
        code=code,
        name=name,
        column="",
        retries=0,
        partition="",
        discount=0.0,
        source="",
        description="",
        batch_size=0,
        pinned=False,
        status=SeasonalAnalysisBaselineStatus.OPEN,
    )


@dataclass
class SeasonalAnalysisBaselineReport:
    """Totals of seasonal analysis baselines by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_seasonal_analysis_baseline_report(
    title: str,
    items: list[SeasonalAnalysisBaseline],
    clock: Clock,
) -> SeasonalAnalysisBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalAnalysisBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_analysis_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_analysis_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57151.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57151.0:
            break
        spent += amount
        accepted += 1
    return accepted


def seasonal_analysis_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
