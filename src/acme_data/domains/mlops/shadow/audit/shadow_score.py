"""Shadow scores: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.mlops.deployment.schedule.weighted_deployment_entry import (
    WeightedDeploymentEntry,
    normalize_weighted_deployment_entry_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ShadowScoreStatus(StrEnum):
    """Where a shadow score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ShadowScore:
    """The record of a shadow score and its current status."""

    code: str
    title: str
    segment: str
    column: str
    unit: str
    quantity: int
    status: ShadowScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowScoreStatus) -> bool:
        match self.status:
            case ShadowScoreStatus.CREATED:
                return next_ == ShadowScoreStatus.RETIRED
            case ShadowScoreStatus.VALIDATED:
                return next_ == ShadowScoreStatus.PUBLISHED or next_ == ShadowScoreStatus.RETIRED
            case ShadowScoreStatus.PUBLISHED:
                return next_ == ShadowScoreStatus.RETIRED
        return False

    def move_to(self, next_: ShadowScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'shadow score'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> ShadowScore:
        return ShadowScore(
            code=self.code,
            title=self.title,
            segment=self.segment,
            column=self.column,
            unit=self.unit,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_shadow_score(code: str, title: str) -> ShadowScore:
    """Starts a shadow score in status created."""
    return ShadowScore(
        code=code,
        title=title,
        segment="",
        column="",
        unit="",
        quantity=0,
        status=ShadowScoreStatus.CREATED,
    )


@dataclass
class ShadowScoreView:
    """How screens and exports show a shadow score."""

    code: str
    title_text: str
    segment: str
    column_text: str
    unit: str
    quantity: str
    status_label: str


def to_shadow_score_view(item: ShadowScore) -> ShadowScoreView:
    return ShadowScoreView(
        code=item.code,
        title_text=item.title,
        segment=truncate(item.segment, 40),
        column_text=truncate(item.column, 120),
        unit=item.unit,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_score_views(items: list[ShadowScore]) -> list[ShadowScoreView]:
    views: list[ShadowScoreView] = []
    for item in items:
        views.append(to_shadow_score_view(item))
    return views


def sum_shadow_score_view(view: ShadowScoreView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def merge_shadow_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_weighted_deployment_entries_for_score(items: list[WeightedDeploymentEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_shadow_scores_from_entry(items: list[WeightedDeploymentEntry]) -> list[ShadowScore]:
    out: list[ShadowScore] = []
    for item in items:
        derived = new_shadow_score(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_shadow_score(item: ShadowScore) -> str:
    return normalize_weighted_deployment_entry_code(item.code)
