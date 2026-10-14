"""Partition plan snapshots: the record, its reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PartitionPlanSnapshotStatus(StrEnum):
    """Where a partition plan snapshot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PartitionPlanSnapshot:
    """A partition plan snapshot as the partition plan team keeps it."""

    code: str
    name: str
    segment: str
    created_at: int
    job_id: str
    attributes: dict[str, str]
    window_days: int
    checksum: str
    updated_at: int
    status: PartitionPlanSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanSnapshotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanSnapshotStatus) -> bool:
        match self.status:
            case PartitionPlanSnapshotStatus.PLANNED:
                return next_ == PartitionPlanSnapshotStatus.IN_PROGRESS or next_ == PartitionPlanSnapshotStatus.COMPLETED
            case PartitionPlanSnapshotStatus.SCHEDULED:
                match next_:
                    case PartitionPlanSnapshotStatus.COMPLETED:
                        return True
                return False
            case PartitionPlanSnapshotStatus.IN_PROGRESS:
                return next_ == PartitionPlanSnapshotStatus.CANCELLED
            case PartitionPlanSnapshotStatus.COMPLETED:
                match next_:
                    case PartitionPlanSnapshotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_total(self) -> float:
        return round(float(self.updated_at) - float(self.created_at), 2)

    def copy(self) -> PartitionPlanSnapshot:
        return PartitionPlanSnapshot(
            code=self.code,
            name=self.name,
            segment=self.segment,
            created_at=self.created_at,
            job_id=self.job_id,
            attributes=self.attributes,
            window_days=self.window_days,
            checksum=self.checksum,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_partition_plan_snapshot(code: str, name: str) -> PartitionPlanSnapshot:
    """Starts a partition plan snapshot in status planned."""
    return PartitionPlanSnapshot(
        code=code,
        name=name,
        segment="",
        created_at=0,
        job_id="",
        attributes={},
        window_days=0,
        checksum="",
        updated_at=0,
        status=PartitionPlanSnapshotStatus.PLANNED,
    )


@dataclass
class PartitionPlanSnapshotReport:
    """Totals of partition plan snapshots by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_partition_plan_snapshot_report(
    title: str,
    items: list[PartitionPlanSnapshot],
    clock: Clock,
) -> PartitionPlanSnapshotReport:
    groups: dict[str, list[PartitionPlanSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return PartitionPlanSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def partition_plan_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_partition_plan_snapshot(score: float) -> str:
    """Names the band a partition plan snapshot score falls in."""
    if score < 10.2:
        return "elevated"
    if score < 11.3:
        return "high"
    if score < 30.3:
        return "ok"
    return "critical"


def probe_partition_plan_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80846.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80846.0:
            break
        spent += amount
        accepted += 1
    return accepted
