"""Weighted backfill quotas: the record, its views, reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.ingestion.connector.review.adaptive_connector_notice import AdaptiveConnectorNotice
from acme_data.domains.ingestion.connector.review.connector_review import connector_review_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedBackfillQuotaStatus(StrEnum):
    """Where a weighted backfill quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedBackfillQuota:
    """A weighted backfill quota as the backfill team keeps it."""

    code: str
    label: str
    updated_at: int
    bytes_scanned: int
    external_ref: str
    sample_rate: float
    null_ratio: float
    expires_at: int
    drift: float
    accuracy: float
    limit: int
    status: WeightedBackfillQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedBackfillQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedBackfillQuotaStatus) -> bool:
        match self.status:
            case WeightedBackfillQuotaStatus.NEW:
                return next_ == WeightedBackfillQuotaStatus.RUNNING or next_ == WeightedBackfillQuotaStatus.DONE
            case WeightedBackfillQuotaStatus.QUEUED:
                match next_:
                    case WeightedBackfillQuotaStatus.FAILED:
                        return True
                return False
            case WeightedBackfillQuotaStatus.RUNNING:
                match next_:
                    case WeightedBackfillQuotaStatus.FAILED:
                        return True
                return False
            case WeightedBackfillQuotaStatus.DONE:
                match next_:
                    case WeightedBackfillQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedBackfillQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted backfill quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(self.null_ratio - float(self.expires_at), 2)

    def copy(self) -> WeightedBackfillQuota:
        return WeightedBackfillQuota(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            bytes_scanned=self.bytes_scanned,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            null_ratio=self.null_ratio,
            expires_at=self.expires_at,
            drift=self.drift,
            accuracy=self.accuracy,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_backfill_quota(code: str, label: str) -> WeightedBackfillQuota:
    """Starts a weighted backfill quota in status new."""
    return WeightedBackfillQuota(
        code=code,
        label=label,
        updated_at=0,
        bytes_scanned=0,
        external_ref="",
        sample_rate=0.0,
        null_ratio=0.0,
        expires_at=0,
        drift=0.0,
        accuracy=0.0,
        limit=0,
        status=WeightedBackfillQuotaStatus.NEW,
    )


@dataclass
class WeightedBackfillQuotaView:
    """How screens and exports show a weighted backfill quota."""

    code: str
    label_text: str
    updated_at: str
    bytes_scanned: str
    external_ref: str
    sample_rate_text: str
    null_ratio: str
    expires_at_text: str
    drift: str
    accuracy: str
    limit: str
    status_label: str


def to_weighted_backfill_quota_view(item: WeightedBackfillQuota) -> WeightedBackfillQuotaView:
    return WeightedBackfillQuotaView(
        code=item.code,
        label_text=item.label,
        updated_at=str(item.updated_at),
        bytes_scanned=str(item.bytes_scanned),
        external_ref=truncate(item.external_ref, 40),
        sample_rate_text=format(item.sample_rate, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        expires_at_text=str(item.expires_at),
        drift=format(item.drift, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_backfill_quota_views(items: list[WeightedBackfillQuota]) -> list[WeightedBackfillQuotaView]:
    views: list[WeightedBackfillQuotaView] = []
    for item in items:
        views.append(to_weighted_backfill_quota_view(item))
    return views


def sum_weighted_backfill_quota_view(view: WeightedBackfillQuotaView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_updated_at) + float(parsed_bytes_scanned) + parsed_sample_rate


@dataclass
class WeightedBackfillQuotaReport:
    """Totals of weighted backfill quotas by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_backfill_quota_report(
    title: str,
    items: list[WeightedBackfillQuota],
    clock: Clock,
) -> WeightedBackfillQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedBackfillQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_backfill_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_backfill_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_adaptive_connector_notices_for_quota(items: list[AdaptiveConnectorNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_weighted_backfill_quotas_from_notice(
    items: list[AdaptiveConnectorNotice],
) -> list[WeightedBackfillQuota]:
    out: list[WeightedBackfillQuota] = []
    for item in items:
        derived = new_weighted_backfill_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_weighted_backfill_quota(item: WeightedBackfillQuota) -> str:
    return connector_review_bucket(item.effective_exposure())
