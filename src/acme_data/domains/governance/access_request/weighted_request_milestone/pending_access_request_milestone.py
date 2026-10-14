"""Pending access request milestones: the record, its calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_draft.global_purpose_batch import (
    GlobalPurposeBatch,
    global_purpose_batch_weight,
)
from acme_data.domains.governance.retention.group.pending_retention_summary import (
    PendingRetentionSummary,
    pending_retention_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingAccessRequestMilestoneStatus(StrEnum):
    """Where a pending access request milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingAccessRequestMilestone:
    """One pending access request milestone, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    sample_rate: float
    sequence: int
    attempts: int
    unit: str
    segment: str
    created_at: int
    watermark: int
    status: PendingAccessRequestMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAccessRequestMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingAccessRequestMilestoneStatus) -> bool:
        match self.status:
            case PendingAccessRequestMilestoneStatus.DRAFT:
                return next_ == PendingAccessRequestMilestoneStatus.PENDING or next_ == PendingAccessRequestMilestoneStatus.ACTIVE
            case PendingAccessRequestMilestoneStatus.PENDING:
                return next_ == PendingAccessRequestMilestoneStatus.SUSPENDED
            case PendingAccessRequestMilestoneStatus.ACTIVE:
                match next_:
                    case PendingAccessRequestMilestoneStatus.SUSPENDED | PendingAccessRequestMilestoneStatus.CLOSED:
                        return True
                return False
            case PendingAccessRequestMilestoneStatus.SUSPENDED:
                match next_:
                    case PendingAccessRequestMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAccessRequestMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending access request milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.sequence) - self.floor_value, 2)

    def copy(self) -> PendingAccessRequestMilestone:
        return PendingAccessRequestMilestone(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            sample_rate=self.sample_rate,
            sequence=self.sequence,
            attempts=self.attempts,
            unit=self.unit,
            segment=self.segment,
            created_at=self.created_at,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_access_request_milestone(code: str, title: str) -> PendingAccessRequestMilestone:
    """Starts a pending access request milestone in status draft."""
    return PendingAccessRequestMilestone(
        code=code,
        title=title,
        floor_value=0.0,
        sample_rate=0.0,
        sequence=0,
        attempts=0,
        unit="",
        segment="",
        created_at=0,
        watermark=0,
        status=PendingAccessRequestMilestoneStatus.DRAFT,
    )


class PendingAccessRequestMilestoneFactor(Protocol):
    """One step of the pending access request milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingAccessRequestMilestone, value: float) -> float: ...


@dataclass
class PercentPendingAccessRequestMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingAccessRequestMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingAccessRequestMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingAccessRequestMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingAccessRequestMilestoneSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: PendingAccessRequestMilestone, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class UnitPendingAccessRequestMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PendingAccessRequestMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingAccessRequestMilestoneEngine:
    """Runs the pending access request milestone steps in order and keeps a trace of each."""

    steps: list[PendingAccessRequestMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingAccessRequestMilestone) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingAccessRequestMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_access_request_milestone_engine() -> PendingAccessRequestMilestoneEngine:
    return PendingAccessRequestMilestoneEngine(
        steps=[PercentPendingAccessRequestMilestoneAdjuster(percent=-7.3), RoundingPendingAccessRequestMilestoneAdjuster(step=0.5), PendingAccessRequestMilestoneSampleRateOffsetAdjuster(weight=0.59), UnitPendingAccessRequestMilestoneAdjuster(factors={"south": 0.87})],
        trace=[],
        floor=2.3,
        ceiling=17310.1,
    )


@dataclass
class PendingAccessRequestMilestoneReport:
    """Totals of pending access request milestones by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_pending_access_request_milestone_report(
    title: str,
    items: list[PendingAccessRequestMilestone],
    clock: Clock,
) -> PendingAccessRequestMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingAccessRequestMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_access_request_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_pending_access_request_milestone_code(code: str) -> str:
    """Puts a pending access request milestone code in its canonical PARM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PARM-"):
        return clean
    return f"PARM-{clean.replace(' ', '-')}"


def pending_access_request_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_purpose_batches_for_milestone(items: list[GlobalPurposeBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_pending_access_request_milestones_from_batch(
    items: list[GlobalPurposeBatch],
) -> list[PendingAccessRequestMilestone]:
    out: list[PendingAccessRequestMilestone] = []
    for item in items:
        derived = new_pending_access_request_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_pending_access_request_milestone(item: PendingAccessRequestMilestone) -> float:
    return global_purpose_batch_weight(2, True)


def summarize_pending_retention_summaries_for_milestone(items: list[PendingRetentionSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_pending_access_request_milestones_from_summary(
    items: list[PendingRetentionSummary],
) -> list[PendingAccessRequestMilestone]:
    out: list[PendingAccessRequestMilestone] = []
    for item in items:
        derived = new_pending_access_request_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_pending_access_request_milestone(item: PendingAccessRequestMilestone) -> str:
    return pending_retention_summary_bucket(item.adjusted_load())
