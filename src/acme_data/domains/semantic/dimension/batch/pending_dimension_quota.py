"""Pending dimension quotas: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingDimensionQuotaStatus(StrEnum):
    """Where a pending dimension quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingDimensionQuota:
    """One pending dimension quota, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    country: str
    description: str
    watermark: int
    rate: float
    tags: list[str]
    status: PendingDimensionQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDimensionQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingDimensionQuotaStatus) -> bool:
        match self.status:
            case PendingDimensionQuotaStatus.PLANNED:
                match next_:
                    case PendingDimensionQuotaStatus.CANCELLED:
                        return True
                return False
            case PendingDimensionQuotaStatus.SCHEDULED:
                match next_:
                    case PendingDimensionQuotaStatus.IN_PROGRESS | PendingDimensionQuotaStatus.COMPLETED:
                        return True
                return False
            case PendingDimensionQuotaStatus.IN_PROGRESS:
                match next_:
                    case PendingDimensionQuotaStatus.COMPLETED | PendingDimensionQuotaStatus.CANCELLED:
                        return True
                return False
            case PendingDimensionQuotaStatus.COMPLETED:
                return next_ == PendingDimensionQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: PendingDimensionQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending dimension quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.rate - float(self.watermark), 2)

    def copy(self) -> PendingDimensionQuota:
        return PendingDimensionQuota(
            code=self.code,
            label=self.label,
            active=self.active,
            country=self.country,
            description=self.description,
            watermark=self.watermark,
            rate=self.rate,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_dimension_quota(code: str, label: str) -> PendingDimensionQuota:
    """Starts a pending dimension quota in status planned."""
    return PendingDimensionQuota(
        code=code,
        label=label,
        active=False,
        country="",
        description="",
        watermark=0,
        rate=0.0,
        tags=[],
        status=PendingDimensionQuotaStatus.PLANNED,
    )


@dataclass
class PendingDimensionQuotaView:
    """How screens and exports show a pending dimension quota."""

    code_text: str
    label: str
    active_text: str
    country: str
    description: str
    watermark: str
    rate: str
    status_label: str


def to_pending_dimension_quota_view(item: PendingDimensionQuota) -> PendingDimensionQuotaView:
    return PendingDimensionQuotaView(
        code_text=item.code,
        label=truncate(item.label, 80),
        active_text=f"{item.active}",
        country=truncate(item.country, 64),
        description=item.description,
        watermark=str(item.watermark),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_dimension_quota_views(items: list[PendingDimensionQuota]) -> list[PendingDimensionQuotaView]:
    views: list[PendingDimensionQuotaView] = []
    for item in items:
        views.append(to_pending_dimension_quota_view(item))
    return views


def sum_pending_dimension_quota_view(view: PendingDimensionQuotaView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_rate = float(view.rate)
    return float(parsed_watermark) + parsed_rate


@dataclass
class PendingDimensionQuotaReport:
    """Totals of pending dimension quotas by country."""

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


def build_pending_dimension_quota_report(
    title: str,
    items: list[PendingDimensionQuota],
    clock: Clock,
) -> PendingDimensionQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingDimensionQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_dimension_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_pending_dimension_quota(score: float) -> str:
    """Names the band a pending dimension quota score falls in."""
    if score < 23.9:
        return "high"
    if score < 60.5:
        return "critical"
    return "medium"
