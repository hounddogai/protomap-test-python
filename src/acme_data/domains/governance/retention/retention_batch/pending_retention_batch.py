"""Pending retention batches: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.governance.retention.retention_rule.capped_retention_variance import (
    classify_capped_retention_variance,
)
from acme_data.domains.governance.retention.retention_rule.regional_retention_rollup import RegionalRetentionRollup
from acme_data.kit.text import normalize


class PendingRetentionBatchStatus(StrEnum):
    """Where a pending retention batch is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingRetentionBatch:
    """One pending retention batch, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    drift: float
    freshness_hours: int
    status: PendingRetentionBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRetentionBatchStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingRetentionBatchStatus) -> bool:
        match self.status:
            case PendingRetentionBatchStatus.DRAFT:
                match next_:
                    case PendingRetentionBatchStatus.PENDING | PendingRetentionBatchStatus.CLOSED:
                        return True
                return False
            case PendingRetentionBatchStatus.PENDING:
                match next_:
                    case PendingRetentionBatchStatus.SUSPENDED | PendingRetentionBatchStatus.CLOSED:
                        return True
                return False
            case PendingRetentionBatchStatus.ACTIVE:
                return next_ == PendingRetentionBatchStatus.SUSPENDED or next_ == PendingRetentionBatchStatus.CLOSED
            case PendingRetentionBatchStatus.SUSPENDED:
                return next_ == PendingRetentionBatchStatus.CLOSED
        return False

    def move_to(self, next_: PendingRetentionBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending retention batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending retention batch'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.drift - float(self.freshness_hours), 2)

    def copy(self) -> PendingRetentionBatch:
        return PendingRetentionBatch(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_retention_batch(code: str, label: str) -> PendingRetentionBatch:
    """Starts a pending retention batch in status draft."""
    return PendingRetentionBatch(
        code=code,
        label=label,
        dataset_id="",
        drift=0.0,
        freshness_hours=0,
        status=PendingRetentionBatchStatus.DRAFT,
    )


@dataclass
class PendingRetentionBatchView:
    """How screens and exports show a pending retention batch."""

    code_text: str
    label_text: str
    dataset_id: str
    drift_text: str
    freshness_hours_text: str
    status_label: str


def to_pending_retention_batch_view(item: PendingRetentionBatch) -> PendingRetentionBatchView:
    return PendingRetentionBatchView(
        code_text=item.code,
        label_text=item.label,
        dataset_id=item.dataset_id,
        drift_text=format(item.drift, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_pending_retention_batch_views(items: list[PendingRetentionBatch]) -> list[PendingRetentionBatchView]:
    views: list[PendingRetentionBatchView] = []
    for item in items:
        views.append(to_pending_retention_batch_view(item))
    return views


def sum_pending_retention_batch_view(view: PendingRetentionBatchView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_drift + float(parsed_freshness_hours)


def pending_retention_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39032.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39032.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_retention_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_regional_retention_rollups_for_batch(items: list[RegionalRetentionRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_pending_retention_batches_from_rollup(
    items: list[RegionalRetentionRollup],
) -> list[PendingRetentionBatch]:
    out: list[PendingRetentionBatch] = []
    for item in items:
        derived = new_pending_retention_batch(item.code + "-plan", item.label())
        out.append(derived)
    return out


def normalize_pending_retention_batch(item: PendingRetentionBatch) -> str:
    return classify_capped_retention_variance(item.adjusted_value())
