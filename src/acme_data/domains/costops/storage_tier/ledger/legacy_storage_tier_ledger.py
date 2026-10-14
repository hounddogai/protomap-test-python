"""Legacy storage tier ledgers: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyStorageTierLedgerStatus(StrEnum):
    """Where a legacy storage tier ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyStorageTierLedger:
    """The record of a legacy storage tier ledger and its current status."""

    code: str
    label: str
    sample_rate: float
    drift: float
    priority: int
    status: LegacyStorageTierLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyStorageTierLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyStorageTierLedgerStatus) -> bool:
        match self.status:
            case LegacyStorageTierLedgerStatus.OPEN:
                return next_ == LegacyStorageTierLedgerStatus.REOPENED
            case LegacyStorageTierLedgerStatus.IN_REVIEW:
                match next_:
                    case LegacyStorageTierLedgerStatus.RESOLVED | LegacyStorageTierLedgerStatus.ARCHIVED:
                        return True
                return False
            case LegacyStorageTierLedgerStatus.RESOLVED:
                match next_:
                    case LegacyStorageTierLedgerStatus.REOPENED:
                        return True
                return False
            case LegacyStorageTierLedgerStatus.REOPENED:
                return next_ == LegacyStorageTierLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyStorageTierLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy storage tier ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy storage tier ledger'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.priority) + self.sample_rate, 2)

    def copy(self) -> LegacyStorageTierLedger:
        return LegacyStorageTierLedger(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            drift=self.drift,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_storage_tier_ledger(code: str, label: str) -> LegacyStorageTierLedger:
    """Starts a legacy storage tier ledger in status open."""
    return LegacyStorageTierLedger(
        code=code,
        label=label,
        sample_rate=0.0,
        drift=0.0,
        priority=0,
        status=LegacyStorageTierLedgerStatus.OPEN,
    )


@dataclass
class LegacyStorageTierLedgerView:
    """How screens and exports show a legacy storage tier ledger."""

    code: str
    label: str
    sample_rate_text: str
    drift: str
    priority: str
    status_label: str


def to_legacy_storage_tier_ledger_view(item: LegacyStorageTierLedger) -> LegacyStorageTierLedgerView:
    return LegacyStorageTierLedgerView(
        code=item.code,
        label=item.label,
        sample_rate_text=format(item.sample_rate, ".2f"),
        drift=format(item.drift, ".2f"),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_storage_tier_ledger_views(items: list[LegacyStorageTierLedger]) -> list[LegacyStorageTierLedgerView]:
    views: list[LegacyStorageTierLedgerView] = []
    for item in items:
        views.append(to_legacy_storage_tier_ledger_view(item))
    return views


def sum_legacy_storage_tier_ledger_view(view: LegacyStorageTierLedgerView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_drift = float(view.drift)
    parsed_priority = int(view.priority)
    return parsed_sample_rate + parsed_drift + float(parsed_priority)


@dataclass
class LegacyStorageTierLedgerReport:
    """Totals of legacy storage tier ledgers by label."""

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


def build_legacy_storage_tier_ledger_report(
    title: str,
    items: list[LegacyStorageTierLedger],
    clock: Clock,
) -> LegacyStorageTierLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyStorageTierLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_legacy_storage_tier_ledger_code(code: str) -> str:
    """Puts a legacy storage tier ledger code in its canonical LSTL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSTL-"):
        return clean
    return f"LSTL-{clean.replace(' ', '-')}"


def legacy_storage_tier_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
