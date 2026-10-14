"""Backfill milestones: the record, its views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.ingestion.mapping.mapping_claim.mapping_tier import MappingTier
from acme_data.domains.ingestion.mapping.mapping_claim.seasonal_mapping_assignment import (
    normalize_seasonal_mapping_assignment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillMilestoneStatus(StrEnum):
    """Where a backfill milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BackfillMilestone:
    """One backfill milestone, with what the planners need to act on it."""

    code: str
    label: str
    discount: float
    rate: float
    visible: bool
    segment: str
    grace_days: int
    bytes_scanned: int
    status: BackfillMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BackfillMilestoneStatus) -> bool:
        match self.status:
            case BackfillMilestoneStatus.PLANNED:
                match next_:
                    case BackfillMilestoneStatus.SCHEDULED | BackfillMilestoneStatus.IN_PROGRESS:
                        return True
                return False
            case BackfillMilestoneStatus.SCHEDULED:
                return next_ == BackfillMilestoneStatus.CANCELLED
            case BackfillMilestoneStatus.IN_PROGRESS:
                match next_:
                    case BackfillMilestoneStatus.COMPLETED:
                        return True
                return False
            case BackfillMilestoneStatus.COMPLETED:
                match next_:
                    case BackfillMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'backfill milestone'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.bytes_scanned) - self.rate, 2)

    def copy(self) -> BackfillMilestone:
        return BackfillMilestone(
            code=self.code,
            label=self.label,
            discount=self.discount,
            rate=self.rate,
            visible=self.visible,
            segment=self.segment,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_backfill_milestone(code: str, label: str) -> BackfillMilestone:
    """Starts a backfill milestone in status planned."""
    return BackfillMilestone(
        code=code,
        label=label,
        discount=0.0,
        rate=0.0,
        visible=False,
        segment="",
        grace_days=0,
        bytes_scanned=0,
        status=BackfillMilestoneStatus.PLANNED,
    )


@dataclass
class BackfillMilestoneView:
    """How screens and exports show a backfill milestone."""

    code_text: str
    label: str
    discount: str
    rate: str
    visible_text: str
    segment_text: str
    grace_days_text: str
    bytes_scanned: str
    status_label: str


def to_backfill_milestone_view(item: BackfillMilestone) -> BackfillMilestoneView:
    return BackfillMilestoneView(
        code_text=truncate(item.code, 120),
        label=item.label,
        discount=format(item.discount, ".2f"),
        rate=format(item.rate, ".2f"),
        visible_text=f"{item.visible}",
        segment_text=item.segment,
        grace_days_text=str(item.grace_days),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_backfill_milestone_views(items: list[BackfillMilestone]) -> list[BackfillMilestoneView]:
    views: list[BackfillMilestoneView] = []
    for item in items:
        views.append(to_backfill_milestone_view(item))
    return views


def sum_backfill_milestone_view(view: BackfillMilestoneView) -> float:
    parsed_discount = float(view.discount)
    parsed_rate = float(view.rate)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_discount + parsed_rate + float(parsed_grace_days)


@dataclass
class BackfillMilestoneReport:
    """Totals of backfill milestones by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_backfill_milestone_report(
    title: str,
    items: list[BackfillMilestone],
    clock: Clock,
) -> BackfillMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return BackfillMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_backfill_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def backfill_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def backfill_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_backfill_milestone_code(code: str) -> str:
    """Puts a backfill milestone code in its canonical BM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BM-"):
        return clean
    return f"BM-{clean.replace(' ', '-')}"


def summarize_mapping_tiers_for_milestone(items: list[MappingTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_backfill_milestones_from_tier(items: list[MappingTier]) -> list[BackfillMilestone]:
    out: list[BackfillMilestone] = []
    for item in items:
        derived = new_backfill_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def project_backfill_milestone(item: BackfillMilestone) -> str:
    return normalize_seasonal_mapping_assignment_code(item.code)
