"""Experiment ledgers: the record, its reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentLedgerStatus(StrEnum):
    """Where a experiment ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ExperimentLedger:
    """A experiment ledger. Its code is unique within a tenant."""

    code: str
    title: str
    sequence: int
    source: str
    minimum: float
    country: str
    updated_at: int
    status: ExperimentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ExperimentLedgerStatus) -> bool:
        match self.status:
            case ExperimentLedgerStatus.PLANNED:
                return next_ == ExperimentLedgerStatus.SCHEDULED
            case ExperimentLedgerStatus.SCHEDULED:
                return next_ == ExperimentLedgerStatus.IN_PROGRESS or next_ == ExperimentLedgerStatus.CANCELLED
            case ExperimentLedgerStatus.IN_PROGRESS:
                match next_:
                    case ExperimentLedgerStatus.COMPLETED:
                        return True
                return False
            case ExperimentLedgerStatus.COMPLETED:
                return next_ == ExperimentLedgerStatus.CANCELLED
        return False

    def move_to(self, next_: ExperimentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.sequence) + float(self.updated_at), 2)

    def copy(self) -> ExperimentLedger:
        return ExperimentLedger(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            source=self.source,
            minimum=self.minimum,
            country=self.country,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_experiment_ledger(code: str, title: str) -> ExperimentLedger:
    """Starts a experiment ledger in status planned."""
    return ExperimentLedger(
        code=code,
        title=title,
        sequence=0,
        source="",
        minimum=0.0,
        country="",
        updated_at=0,
        status=ExperimentLedgerStatus.PLANNED,
    )


@dataclass
class ExperimentLedgerReport:
    """Totals of experiment ledgers by source."""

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


def build_experiment_ledger_report(
    title: str,
    items: list[ExperimentLedger],
    clock: Clock,
) -> ExperimentLedgerReport:
    groups: dict[str, list[ExperimentLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ExperimentLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def experiment_ledger_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def experiment_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
