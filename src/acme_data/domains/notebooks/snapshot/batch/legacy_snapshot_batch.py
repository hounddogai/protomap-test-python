"""Legacy snapshot batches: the record, its calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacySnapshotBatchStatus(StrEnum):
    """Where a legacy snapshot batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacySnapshotBatch:
    """One legacy snapshot batch, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    priority: int
    bytes_scanned: int
    status: LegacySnapshotBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacySnapshotBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacySnapshotBatchStatus) -> bool:
        match self.status:
            case LegacySnapshotBatchStatus.REQUESTED:
                return next_ == LegacySnapshotBatchStatus.EXPIRED
            case LegacySnapshotBatchStatus.GRANTED:
                match next_:
                    case LegacySnapshotBatchStatus.REVOKED | LegacySnapshotBatchStatus.EXPIRED:
                        return True
                return False
            case LegacySnapshotBatchStatus.REVOKED:
                match next_:
                    case LegacySnapshotBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacySnapshotBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy snapshot batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy snapshot batch'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.sample_rate, 2)

    def copy(self) -> LegacySnapshotBatch:
        return LegacySnapshotBatch(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            priority=self.priority,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_snapshot_batch(code: str, title: str) -> LegacySnapshotBatch:
    """Starts a legacy snapshot batch in status requested."""
    return LegacySnapshotBatch(
        code=code,
        title=title,
        sample_rate=0.0,
        priority=0,
        bytes_scanned=0,
        status=LegacySnapshotBatchStatus.REQUESTED,
    )


class LegacySnapshotBatchAdjuster(Protocol):
    """One step of the legacy snapshot batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacySnapshotBatch, value: float) -> float: ...


@dataclass
class RoundingLegacySnapshotBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacySnapshotBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacySnapshotBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacySnapshotBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacySnapshotBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacySnapshotBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacySnapshotBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacySnapshotBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacySnapshotBatchEngine:
    """Runs the legacy snapshot batch steps in order and keeps a trace of each."""

    steps: list[LegacySnapshotBatchAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacySnapshotBatch) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacySnapshotBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_snapshot_batch_engine(flags: Registry) -> LegacySnapshotBatchEngine:
    return LegacySnapshotBatchEngine(
        steps=[RoundingLegacySnapshotBatchAdjuster(step=1.0), FlaggedLegacySnapshotBatchAdjuster(flags=flags, flag="legacy-snapshot-batch-scheduled", percent=-4.2), CapLegacySnapshotBatchAdjuster(cap=27428.0), MinimumLegacySnapshotBatchAdjuster(minimum=8.4)],
        trace=[],
        floor=4.9,
        ceiling=27051.0,
    )


@dataclass
class LegacySnapshotBatchReport:
    """Totals of legacy snapshot batches by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_legacy_snapshot_batch_report(
    title: str,
    items: list[LegacySnapshotBatch],
    clock: Clock,
) -> LegacySnapshotBatchReport:
    groups: dict[str, list[LegacySnapshotBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacySnapshotBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return LegacySnapshotBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_snapshot_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92370.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92370.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_snapshot_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
