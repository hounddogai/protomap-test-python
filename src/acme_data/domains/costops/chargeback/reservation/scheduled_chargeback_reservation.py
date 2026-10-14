"""Scheduled chargeback reservations: the record, its views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.costops.storage_tier.template.storage_tier_template import (
    StorageTierTemplate,
    normalize_storage_tier_template_code,
)
from acme_data.domains.costops.warehouse_credit.schedule.legacy_warehouse_credit_tier import (
    LegacyWarehouseCreditTier,
)
from acme_data.domains.costops.warehouse_credit.schedule.warehouse_credit_schedule import (
    warehouse_credit_schedule_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledChargebackReservationStatus(StrEnum):
    """Where a scheduled chargeback reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledChargebackReservation:
    """One scheduled chargeback reservation, with what the planners need to act on it."""

    code: str
    label: str
    feature_name: str
    limit: int
    margin: float
    row_count: int
    name: str
    timezone: str
    status: ScheduledChargebackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledChargebackReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledChargebackReservationStatus) -> bool:
        match self.status:
            case ScheduledChargebackReservationStatus.NEW:
                match next_:
                    case ScheduledChargebackReservationStatus.DONE | ScheduledChargebackReservationStatus.FAILED:
                        return True
                return False
            case ScheduledChargebackReservationStatus.QUEUED:
                return next_ == ScheduledChargebackReservationStatus.DONE
            case ScheduledChargebackReservationStatus.RUNNING:
                return next_ == ScheduledChargebackReservationStatus.DONE
            case ScheduledChargebackReservationStatus.DONE:
                match next_:
                    case ScheduledChargebackReservationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledChargebackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled chargeback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled chargeback reservation'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.row_count) - self.margin, 2)

    def copy(self) -> ScheduledChargebackReservation:
        return ScheduledChargebackReservation(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            limit=self.limit,
            margin=self.margin,
            row_count=self.row_count,
            name=self.name,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_chargeback_reservation(code: str, label: str) -> ScheduledChargebackReservation:
    """Starts a scheduled chargeback reservation in status new."""
    return ScheduledChargebackReservation(
        code=code,
        label=label,
        feature_name="",
        limit=0,
        margin=0.0,
        row_count=0,
        name="",
        timezone="",
        status=ScheduledChargebackReservationStatus.NEW,
    )


@dataclass
class ScheduledChargebackReservationView:
    """How screens and exports show a scheduled chargeback reservation."""

    code_text: str
    label: str
    feature_name_text: str
    limit: str
    margin_text: str
    row_count: str
    name: str
    timezone: str
    status_label: str


def to_scheduled_chargeback_reservation_view(
    item: ScheduledChargebackReservation,
) -> ScheduledChargebackReservationView:
    return ScheduledChargebackReservationView(
        code_text=item.code,
        label=truncate(item.label, 64),
        feature_name_text=item.feature_name,
        limit=str(item.limit),
        margin_text=format(item.margin, ".2f"),
        row_count=str(item.row_count),
        name=item.name,
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_chargeback_reservation_views(
    items: list[ScheduledChargebackReservation],
) -> list[ScheduledChargebackReservationView]:
    views: list[ScheduledChargebackReservationView] = []
    for item in items:
        views.append(to_scheduled_chargeback_reservation_view(item))
    return views


def sum_scheduled_chargeback_reservation_view(view: ScheduledChargebackReservationView) -> float:
    parsed_limit = int(view.limit)
    parsed_margin = float(view.margin_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_limit) + parsed_margin + float(parsed_row_count)


@dataclass
class ScheduledChargebackReservationReport:
    """Totals of scheduled chargeback reservations by label."""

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


def build_scheduled_chargeback_reservation_report(
    title: str,
    items: list[ScheduledChargebackReservation],
    clock: Clock,
) -> ScheduledChargebackReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledChargebackReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_chargeback_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def scheduled_chargeback_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71323.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71323.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_storage_tier_templates_for_reservation(items: list[StorageTierTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_chargeback_reservations_from_template(
    items: list[StorageTierTemplate],
) -> list[ScheduledChargebackReservation]:
    out: list[ScheduledChargebackReservation] = []
    for item in items:
        derived = new_scheduled_chargeback_reservation(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_scheduled_chargeback_reservation(item: ScheduledChargebackReservation) -> str:
    return normalize_storage_tier_template_code(item.code)


def summarize_legacy_warehouse_credit_tiers_for_reservation(
    items: list[LegacyWarehouseCreditTier],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_scheduled_chargeback_reservations_from_tier(
    items: list[LegacyWarehouseCreditTier],
) -> list[ScheduledChargebackReservation]:
    out: list[ScheduledChargebackReservation] = []
    for item in items:
        derived = new_scheduled_chargeback_reservation(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_scheduled_chargeback_reservation(item: ScheduledChargebackReservation) -> str:
    return warehouse_credit_schedule_bucket(item.adjusted_load())
