"""Mapping rollups: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingRollupStatus(StrEnum):
    """Where a mapping rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MappingRollup:
    """A mapping rollup as the mapping team keeps it."""

    code: str
    label: str
    watermark: int
    currency: str
    dataset_id: str
    feature_name: str
    starts_at: int
    region: str
    status: MappingRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MappingRollupStatus) -> bool:
        match self.status:
            case MappingRollupStatus.OPEN:
                return next_ == MappingRollupStatus.IN_REVIEW or next_ == MappingRollupStatus.REOPENED
            case MappingRollupStatus.IN_REVIEW:
                return next_ == MappingRollupStatus.REOPENED or next_ == MappingRollupStatus.ARCHIVED
            case MappingRollupStatus.RESOLVED:
                return next_ == MappingRollupStatus.REOPENED or next_ == MappingRollupStatus.ARCHIVED
            case MappingRollupStatus.REOPENED:
                match next_:
                    case MappingRollupStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.starts_at) + float(self.watermark), 2)

    def copy(self) -> MappingRollup:
        return MappingRollup(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            currency=self.currency,
            dataset_id=self.dataset_id,
            feature_name=self.feature_name,
            starts_at=self.starts_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_mapping_rollup(code: str, label: str) -> MappingRollup:
    """Starts a mapping rollup in status open."""
    return MappingRollup(
        code=code,
        label=label,
        watermark=0,
        currency="",
        dataset_id="",
        feature_name="",
        starts_at=0,
        region="",
        status=MappingRollupStatus.OPEN,
    )


@dataclass
class MappingRollupView:
    """How screens and exports show a mapping rollup."""

    code: str
    label: str
    watermark: str
    currency_text: str
    dataset_id_text: str
    feature_name_text: str
    starts_at_text: str
    region: str
    status_label: str


def to_mapping_rollup_view(item: MappingRollup) -> MappingRollupView:
    return MappingRollupView(
        code=item.code,
        label=item.label,
        watermark=str(item.watermark),
        currency_text=item.currency,
        dataset_id_text=truncate(item.dataset_id, 64),
        feature_name_text=item.feature_name,
        starts_at_text=str(item.starts_at),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_rollup_views(items: list[MappingRollup]) -> list[MappingRollupView]:
    views: list[MappingRollupView] = []
    for item in items:
        views.append(to_mapping_rollup_view(item))
    return views


def sum_mapping_rollup_view(view: MappingRollupView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_watermark) + float(parsed_starts_at)


@dataclass
class MappingRollupReport:
    """Totals of mapping rollups by region."""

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


def build_mapping_rollup_report(title: str, items: list[MappingRollup], clock: Clock) -> MappingRollupReport:
    groups: dict[str, list[MappingRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MappingRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return MappingRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def mapping_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_mapping_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
