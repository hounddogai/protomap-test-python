"""Strict snapshot ledgers: the record, its views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictSnapshotLedgerStatus(StrEnum):
    """Where a strict snapshot ledger is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictSnapshotLedger:
    """The record of a strict snapshot ledger and its current status."""

    code: str
    title: str
    amount: float
    checksum: str
    floor_value: float
    discount: float
    starts_at: int
    budget: float
    region: str
    status: StrictSnapshotLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSnapshotLedgerStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictSnapshotLedgerStatus) -> bool:
        match self.status:
            case StrictSnapshotLedgerStatus.PROPOSED:
                match next_:
                    case StrictSnapshotLedgerStatus.APPROVED:
                        return True
                return False
            case StrictSnapshotLedgerStatus.APPROVED:
                match next_:
                    case StrictSnapshotLedgerStatus.REJECTED:
                        return True
                return False
            case StrictSnapshotLedgerStatus.REJECTED:
                return next_ == StrictSnapshotLedgerStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictSnapshotLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict snapshot ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'strict snapshot ledger'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.starts_at) * self.floor_value, 2)

    def copy(self) -> StrictSnapshotLedger:
        return StrictSnapshotLedger(
            code=self.code,
            title=self.title,
            amount=self.amount,
            checksum=self.checksum,
            floor_value=self.floor_value,
            discount=self.discount,
            starts_at=self.starts_at,
            budget=self.budget,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_snapshot_ledger(code: str, title: str) -> StrictSnapshotLedger:
    """Starts a strict snapshot ledger in status proposed."""
    return StrictSnapshotLedger(
        code=code,
        title=title,
        amount=0.0,
        checksum="",
        floor_value=0.0,
        discount=0.0,
        starts_at=0,
        budget=0.0,
        region="",
        status=StrictSnapshotLedgerStatus.PROPOSED,
    )


@dataclass
class StrictSnapshotLedgerView:
    """How screens and exports show a strict snapshot ledger."""

    code: str
    title: str
    amount_text: str
    checksum: str
    floor_value: str
    discount_text: str
    starts_at: str
    budget_text: str
    region_text: str
    status_label: str


def to_strict_snapshot_ledger_view(item: StrictSnapshotLedger) -> StrictSnapshotLedgerView:
    return StrictSnapshotLedgerView(
        code=item.code,
        title=truncate(item.title, 120),
        amount_text=format(item.amount, ".2f"),
        checksum=item.checksum,
        floor_value=format(item.floor_value, ".2f"),
        discount_text=format(item.discount, ".2f"),
        starts_at=str(item.starts_at),
        budget_text=format(item.budget, ".2f"),
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_strict_snapshot_ledger_views(items: list[StrictSnapshotLedger]) -> list[StrictSnapshotLedgerView]:
    views: list[StrictSnapshotLedgerView] = []
    for item in items:
        views.append(to_strict_snapshot_ledger_view(item))
    return views


def sum_strict_snapshot_ledger_view(view: StrictSnapshotLedgerView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_floor_value = float(view.floor_value)
    parsed_discount = float(view.discount_text)
    return parsed_amount + parsed_floor_value + parsed_discount


@dataclass
class StrictSnapshotLedgerReport:
    """Totals of strict snapshot ledgers by region."""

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


def build_strict_snapshot_ledger_report(
    title: str,
    items: list[StrictSnapshotLedger],
    clock: Clock,
) -> StrictSnapshotLedgerReport:
    groups: dict[str, list[StrictSnapshotLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictSnapshotLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return StrictSnapshotLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_snapshot_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68733.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68733.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_snapshot_ledger(score: float) -> str:
    """Names the band a strict snapshot ledger score falls in."""
    if score < 43.4:
        return "elevated"
    if score < 59.9:
        return "low"
    if score < 65.2:
        return "ok"
    return "medium"


def strict_snapshot_ledger_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
