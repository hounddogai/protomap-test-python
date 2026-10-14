"""Scheduled sync run tiers: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_mapping.lenient_connector_ledger import LenientConnectorLedger
from acme_data.domains.ingestion.connector.connector_mapping.tiered_connector_mapping import (
    classify_tiered_connector_mapping,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSyncRunTierStatus(StrEnum):
    """Where a scheduled sync run tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledSyncRunTier:
    """One scheduled sync run tier, with what the planners need to act on it."""

    code: str
    name: str
    starts_at: int
    checksum: str
    dataset_id: str
    channel: str
    status: ScheduledSyncRunTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSyncRunTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSyncRunTierStatus) -> bool:
        match self.status:
            case ScheduledSyncRunTierStatus.OPEN:
                return next_ == ScheduledSyncRunTierStatus.ARCHIVED
            case ScheduledSyncRunTierStatus.IN_REVIEW:
                return next_ == ScheduledSyncRunTierStatus.REOPENED or next_ == ScheduledSyncRunTierStatus.ARCHIVED
            case ScheduledSyncRunTierStatus.RESOLVED:
                match next_:
                    case ScheduledSyncRunTierStatus.REOPENED | ScheduledSyncRunTierStatus.ARCHIVED:
                        return True
                return False
            case ScheduledSyncRunTierStatus.REOPENED:
                match next_:
                    case ScheduledSyncRunTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledSyncRunTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled sync run tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> ScheduledSyncRunTier:
        return ScheduledSyncRunTier(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            checksum=self.checksum,
            dataset_id=self.dataset_id,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_sync_run_tier(code: str, name: str) -> ScheduledSyncRunTier:
    """Starts a scheduled sync run tier in status open."""
    return ScheduledSyncRunTier(
        code=code,
        name=name,
        starts_at=0,
        checksum="",
        dataset_id="",
        channel="",
        status=ScheduledSyncRunTierStatus.OPEN,
    )


class ScheduledSyncRunTierAdjuster(Protocol):
    """One step of the scheduled sync run tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSyncRunTier, value: float) -> float: ...


@dataclass
class RoundingScheduledSyncRunTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSyncRunTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledSyncRunTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledSyncRunTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledSyncRunTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledSyncRunTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledSyncRunTierEngine:
    """Runs the scheduled sync run tier steps in order and keeps a trace of each."""

    steps: list[ScheduledSyncRunTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledSyncRunTier) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledSyncRunTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_sync_run_tier_engine(flags: Registry) -> ScheduledSyncRunTierEngine:
    return ScheduledSyncRunTierEngine(
        steps=[RoundingScheduledSyncRunTierAdjuster(step=0.1), FlaggedScheduledSyncRunTierAdjuster(flags=flags, flag="scheduled-sync-run-tier-scheduled", percent=1.4), MinimumScheduledSyncRunTierAdjuster(minimum=48.2)],
        trace=[],
        floor=2.2,
        ceiling=66954.6,
    )


@dataclass
class ScheduledSyncRunTierReport:
    """Totals of scheduled sync run tiers by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_scheduled_sync_run_tier_report(
    title: str,
    items: list[ScheduledSyncRunTier],
    clock: Clock,
) -> ScheduledSyncRunTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledSyncRunTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_sync_run_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-sync-run-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_sync_run_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67201.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67201.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_connector_ledgers_for_tier(items: list[LenientConnectorLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_scheduled_sync_run_tiers_from_ledger(items: list[LenientConnectorLedger]) -> list[ScheduledSyncRunTier]:
    out: list[ScheduledSyncRunTier] = []
    for item in items:
        derived = new_scheduled_sync_run_tier(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_scheduled_sync_run_tier(item: ScheduledSyncRunTier) -> str:
    return classify_tiered_connector_mapping(item.measured_value())
