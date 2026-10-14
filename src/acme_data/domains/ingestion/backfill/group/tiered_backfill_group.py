"""Tiered backfill groups: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.ingestion.backfill.strict_backfill_score.manual_backfill_score import ManualBackfillScore
from acme_data.domains.ingestion.backfill.strict_backfill_score.regional_backfill_request import (
    normalize_regional_backfill_request_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredBackfillGroupStatus(StrEnum):
    """Where a tiered backfill group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredBackfillGroup:
    """One tiered backfill group, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    unit: str
    watermark: int
    retries: int
    bytes_scanned: int
    window_days: int
    status: TieredBackfillGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBackfillGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredBackfillGroupStatus) -> bool:
        match self.status:
            case TieredBackfillGroupStatus.CREATED:
                return next_ == TieredBackfillGroupStatus.PUBLISHED or next_ == TieredBackfillGroupStatus.RETIRED
            case TieredBackfillGroupStatus.VALIDATED:
                return next_ == TieredBackfillGroupStatus.RETIRED
            case TieredBackfillGroupStatus.PUBLISHED:
                return next_ == TieredBackfillGroupStatus.RETIRED
        return False

    def move_to(self, next_: TieredBackfillGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered backfill group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'tiered backfill group'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.window_days) * float(self.retries), 2)

    def copy(self) -> TieredBackfillGroup:
        return TieredBackfillGroup(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            unit=self.unit,
            watermark=self.watermark,
            retries=self.retries,
            bytes_scanned=self.bytes_scanned,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tiered_backfill_group(code: str, label: str) -> TieredBackfillGroup:
    """Starts a tiered backfill group in status created."""
    return TieredBackfillGroup(
        code=code,
        label=label,
        owner_id="",
        unit="",
        watermark=0,
        retries=0,
        bytes_scanned=0,
        window_days=0,
        status=TieredBackfillGroupStatus.CREATED,
    )


@dataclass
class TieredBackfillGroupReport:
    """Totals of tiered backfill groups by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_tiered_backfill_group_report(
    title: str,
    items: list[TieredBackfillGroup],
    clock: Clock,
) -> TieredBackfillGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredBackfillGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_backfill_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_backfill_group_code(code: str) -> str:
    """Puts a tiered backfill group code in its canonical TBG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TBG-"):
        return clean
    return f"TBG-{clean.replace(' ', '-')}"


def summarize_manual_backfill_scores_for_group(items: list[ManualBackfillScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_tiered_backfill_groups_from_score(items: list[ManualBackfillScore]) -> list[TieredBackfillGroup]:
    out: list[TieredBackfillGroup] = []
    for item in items:
        derived = new_tiered_backfill_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_tiered_backfill_group(item: TieredBackfillGroup) -> str:
    return normalize_regional_backfill_request_code(item.code)
