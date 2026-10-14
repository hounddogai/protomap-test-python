"""Tiered consent baselines: the record, its views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.governance.retention.score.adaptive_retention_score import AdaptiveRetentionScore
from acme_data.domains.governance.retention.score.retention_segment import normalize_retention_segment_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredConsentBaselineStatus(StrEnum):
    """Where a tiered consent baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredConsentBaseline:
    """One tiered consent baseline, with what the planners need to act on it."""

    code: str
    name: str
    maximum: float
    source: str
    contact_email: str
    partition: str
    status: TieredConsentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConsentBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredConsentBaselineStatus) -> bool:
        match self.status:
            case TieredConsentBaselineStatus.CREATED:
                return next_ == TieredConsentBaselineStatus.VALIDATED or next_ == TieredConsentBaselineStatus.RETIRED
            case TieredConsentBaselineStatus.VALIDATED:
                match next_:
                    case TieredConsentBaselineStatus.RETIRED:
                        return True
                return False
            case TieredConsentBaselineStatus.PUBLISHED:
                match next_:
                    case TieredConsentBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredConsentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered consent baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> TieredConsentBaseline:
        return TieredConsentBaseline(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            source=self.source,
            contact_email=self.contact_email,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_consent_baseline(code: str, name: str) -> TieredConsentBaseline:
    """Starts a tiered consent baseline in status created."""
    return TieredConsentBaseline(
        code=code,
        name=name,
        maximum=0.0,
        source="",
        contact_email="",
        partition="",
        status=TieredConsentBaselineStatus.CREATED,
    )


@dataclass
class TieredConsentBaselineView:
    """How screens and exports show a tiered consent baseline."""

    code: str
    name_text: str
    maximum: str
    source: str
    contact_email: str
    partition: str
    status_label: str


def to_tiered_consent_baseline_view(item: TieredConsentBaseline) -> TieredConsentBaselineView:
    return TieredConsentBaselineView(
        code=truncate(item.code, 120),
        name_text=truncate(item.name, 64),
        maximum=format(item.maximum, ".2f"),
        source=item.source,
        contact_email=item.contact_email,
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_consent_baseline_views(items: list[TieredConsentBaseline]) -> list[TieredConsentBaselineView]:
    views: list[TieredConsentBaselineView] = []
    for item in items:
        views.append(to_tiered_consent_baseline_view(item))
    return views


def sum_tiered_consent_baseline_view(view: TieredConsentBaselineView) -> float:
    parsed_maximum = float(view.maximum)
    return parsed_maximum


@dataclass
class TieredConsentBaselineReport:
    """Totals of tiered consent baselines by source."""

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


def build_tiered_consent_baseline_report(
    title: str,
    items: list[TieredConsentBaseline],
    clock: Clock,
) -> TieredConsentBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredConsentBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_consent_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tiered_consent_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_retention_scores_for_baseline(items: list[AdaptiveRetentionScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_tiered_consent_baselines_from_score(items: list[AdaptiveRetentionScore]) -> list[TieredConsentBaseline]:
    out: list[TieredConsentBaseline] = []
    for item in items:
        derived = new_tiered_consent_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_tiered_consent_baseline(item: TieredConsentBaseline) -> str:
    return normalize_retention_segment_code(item.code)
