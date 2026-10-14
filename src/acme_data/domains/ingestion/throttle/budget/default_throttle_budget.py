"""Default throttle budgets: the record, its reports, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.ingestion.sync_run.record_item.lenient_sync_run_manifest import (
    lenient_sync_run_manifest_bucket,
)
from acme_data.domains.ingestion.sync_run.record_item.scheduled_sync_run_record import ScheduledSyncRunRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultThrottleBudgetStatus(StrEnum):
    """Where a default throttle budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultThrottleBudget:
    """A default throttle budget as the throttle team keeps it."""

    code: str
    label: str
    partition: str
    minimum: float
    feature_name: str
    rate: float
    dataset_id: str
    ratio: float
    updated_at: int
    status: DefaultThrottleBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultThrottleBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultThrottleBudgetStatus) -> bool:
        match self.status:
            case DefaultThrottleBudgetStatus.DRAFT:
                match next_:
                    case DefaultThrottleBudgetStatus.CLOSED:
                        return True
                return False
            case DefaultThrottleBudgetStatus.PENDING:
                match next_:
                    case DefaultThrottleBudgetStatus.ACTIVE | DefaultThrottleBudgetStatus.SUSPENDED:
                        return True
                return False
            case DefaultThrottleBudgetStatus.ACTIVE:
                match next_:
                    case DefaultThrottleBudgetStatus.SUSPENDED | DefaultThrottleBudgetStatus.CLOSED:
                        return True
                return False
            case DefaultThrottleBudgetStatus.SUSPENDED:
                return next_ == DefaultThrottleBudgetStatus.CLOSED
        return False

    def move_to(self, next_: DefaultThrottleBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default throttle budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_value(self) -> float:
        return round(self.rate + self.ratio, 2)

    def copy(self) -> DefaultThrottleBudget:
        return DefaultThrottleBudget(
            code=self.code,
            label=self.label,
            partition=self.partition,
            minimum=self.minimum,
            feature_name=self.feature_name,
            rate=self.rate,
            dataset_id=self.dataset_id,
            ratio=self.ratio,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_throttle_budget(code: str, label: str) -> DefaultThrottleBudget:
    """Starts a default throttle budget in status draft."""
    return DefaultThrottleBudget(
        code=code,
        label=label,
        partition="",
        minimum=0.0,
        feature_name="",
        rate=0.0,
        dataset_id="",
        ratio=0.0,
        updated_at=0,
        status=DefaultThrottleBudgetStatus.DRAFT,
    )


@dataclass
class DefaultThrottleBudgetReport:
    """Totals of default throttle budgets by label."""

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


def build_default_throttle_budget_report(
    title: str,
    items: list[DefaultThrottleBudget],
    clock: Clock,
) -> DefaultThrottleBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultThrottleBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_throttle_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_default_throttle_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_sync_run_records_for_budget(items: list[ScheduledSyncRunRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_default_throttle_budgets_from_record(items: list[ScheduledSyncRunRecord]) -> list[DefaultThrottleBudget]:
    out: list[DefaultThrottleBudget] = []
    for item in items:
        derived = new_default_throttle_budget(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_default_throttle_budget(item: DefaultThrottleBudget) -> str:
    return lenient_sync_run_manifest_bucket(item.net_value())
