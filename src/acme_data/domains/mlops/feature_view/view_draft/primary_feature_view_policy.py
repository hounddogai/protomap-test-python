"""Primary feature view policies: the record, its reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryFeatureViewPolicyStatus(StrEnum):
    """Where a primary feature view policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryFeatureViewPolicy:
    """A primary feature view policy. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    null_ratio: float
    quantity: int
    margin: float
    discount: float
    country: str
    rate: float
    status: PrimaryFeatureViewPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryFeatureViewPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryFeatureViewPolicyStatus) -> bool:
        match self.status:
            case PrimaryFeatureViewPolicyStatus.OPEN:
                match next_:
                    case PrimaryFeatureViewPolicyStatus.REOPENED:
                        return True
                return False
            case PrimaryFeatureViewPolicyStatus.IN_REVIEW:
                match next_:
                    case PrimaryFeatureViewPolicyStatus.RESOLVED:
                        return True
                return False
            case PrimaryFeatureViewPolicyStatus.RESOLVED:
                return next_ == PrimaryFeatureViewPolicyStatus.REOPENED
            case PrimaryFeatureViewPolicyStatus.REOPENED:
                return next_ == PrimaryFeatureViewPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryFeatureViewPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary feature view policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary feature view policy'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.margin + self.null_ratio, 2)

    def copy(self) -> PrimaryFeatureViewPolicy:
        return PrimaryFeatureViewPolicy(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            null_ratio=self.null_ratio,
            quantity=self.quantity,
            margin=self.margin,
            discount=self.discount,
            country=self.country,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_feature_view_policy(code: str, label: str) -> PrimaryFeatureViewPolicy:
    """Starts a primary feature view policy in status open."""
    return PrimaryFeatureViewPolicy(
        code=code,
        label=label,
        freshness_hours=0,
        null_ratio=0.0,
        quantity=0,
        margin=0.0,
        discount=0.0,
        country="",
        rate=0.0,
        status=PrimaryFeatureViewPolicyStatus.OPEN,
    )


@dataclass
class PrimaryFeatureViewPolicyReport:
    """Totals of primary feature view policies by country."""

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


def build_primary_feature_view_policy_report(
    title: str,
    items: list[PrimaryFeatureViewPolicy],
    clock: Clock,
) -> PrimaryFeatureViewPolicyReport:
    groups: dict[str, list[PrimaryFeatureViewPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryFeatureViewPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return PrimaryFeatureViewPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_feature_view_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def primary_feature_view_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_primary_feature_view_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
